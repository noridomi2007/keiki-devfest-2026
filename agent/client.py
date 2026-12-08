from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
MAX_GEMINI_API_KEYS = 10
FALLBACK_GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.1-flash-lite",
)
_DEPRECATED_MODEL_ALIASES = {
    "gemini-2.0-flash": DEFAULT_GEMINI_MODEL,
    "models/gemini-2.0-flash": DEFAULT_GEMINI_MODEL,
    "gemini-2.5-flash": DEFAULT_GEMINI_MODEL,
    "models/gemini-2.5-flash": DEFAULT_GEMINI_MODEL,
    "gemini-2.5-flash-lite": DEFAULT_GEMINI_MODEL,
    "models/gemini-2.5-flash-lite": DEFAULT_GEMINI_MODEL,
    "gemini-3.8-flash": DEFAULT_GEMINI_MODEL,
    "models/gemini-3.8-flash": DEFAULT_GEMINI_MODEL,
}

_POOL_LOCK = threading.Lock()
_KEY_COOLDOWN_UNTIL: dict[str, float] = {}
_LAST_HEALTHY_KEY: str = ""


def _split_key_candidates(raw: str | None) -> list[str]:
    if not raw:
        return []
    parts = [p.strip() for p in raw.replace("\n", ",").replace(";", ",").split(",")]
    return [p for p in parts if p]


def resolve_gemini_api_keys(explicit_key: str | None = None) -> list[str]:
    """
    Resolve up to 10 deduplicated Gemini API keys in priority order:
    1. explicit_key (single key or comma-separated)
    2. GEMINI_API_KEY
    3. GEMINI_API_KEY_1 .. GEMINI_API_KEY_10
    4. GEMINI_API_KEYS (comma-separated list)
    """
    candidates: list[str] = []
    candidates.extend(_split_key_candidates(explicit_key))
    candidates.extend(_split_key_candidates(os.environ.get("GEMINI_API_KEY", "")))
    for idx in range(1, MAX_GEMINI_API_KEYS + 1):
        candidates.extend(_split_key_candidates(os.environ.get(f"GEMINI_API_KEY_{idx}", "")))
    candidates.extend(_split_key_candidates(os.environ.get("GEMINI_API_KEYS", "")))
    deduped = list(dict.fromkeys(candidates))
    return deduped[:MAX_GEMINI_API_KEYS]


def ordered_gemini_api_keys(explicit_key: str | None = None) -> list[str]:
    """
    Return configured keys ordered so healthy (non-cooled-down) keys come first,
    starting from the last known healthy key, with cooled-down keys as last resort.
    """
    keys = resolve_gemini_api_keys(explicit_key)
    if len(keys) <= 1:
        return keys

    now = time.monotonic()
    with _POOL_LOCK:
        # Rotate list so last healthy key is tried first
        if _LAST_HEALTHY_KEY in keys:
            pos = keys.index(_LAST_HEALTHY_KEY)
            rotated = keys[pos:] + keys[:pos]
        else:
            rotated = list(keys)

        ready = [k for k in rotated if _KEY_COOLDOWN_UNTIL.get(k, 0.0) <= now]
        cooling = sorted(
            [k for k in rotated if _KEY_COOLDOWN_UNTIL.get(k, 0.0) > now],
            key=lambda k: _KEY_COOLDOWN_UNTIL.get(k, 0.0),
        )
    return ready + cooling


def mark_gemini_key_cooldown(api_key: str, seconds: float) -> None:
    if not api_key or seconds <= 0:
        return
    with _POOL_LOCK:
        _KEY_COOLDOWN_UNTIL[api_key] = time.monotonic() + seconds


def mark_gemini_key_healthy(api_key: str) -> None:
    global _LAST_HEALTHY_KEY
    if not api_key:
        return
    with _POOL_LOCK:
        _KEY_COOLDOWN_UNTIL.pop(api_key, None)
        _LAST_HEALTHY_KEY = api_key


def reset_gemini_key_pool() -> None:
    """Clear in-memory cooldown state (used by tests)."""
    global _LAST_HEALTHY_KEY
    with _POOL_LOCK:
        _KEY_COOLDOWN_UNTIL.clear()
        _LAST_HEALTHY_KEY = ""


def resolve_gemini_api_key(explicit_key: str | None = None) -> str:
    """Resolve the currently preferred active Gemini API key (first healthy key in pool)."""
    keys = ordered_gemini_api_keys(explicit_key)
    return keys[0] if keys else ""


def resolve_gemini_model(explicit_model: str | None = None) -> str:
    """Resolve active Gemini model and upgrade deprecated/slow aliases automatically."""
    raw = (explicit_model or os.environ.get("GEMINI_MODEL", "") or DEFAULT_GEMINI_MODEL).strip()
    return _DEPRECATED_MODEL_ALIASES.get(raw, raw)


def build_candidate_models(explicit_model: str | None = None) -> list[str]:
    """Build ordered, deduplicated Gemini model fallback chain starting from the active model."""
    primary = resolve_gemini_model(explicit_model)
    return list(dict.fromkeys([primary, *FALLBACK_GEMINI_MODELS]))


def create_gemini_client(api_key: str) -> Any:
    """
    Create a configured google-genai Client supporting both:
    - Google AI Studio API keys (AIzaSy...)
    - Google Cloud account-bound Gemini API keys (AQ....) via generativelanguage.googleapis.com
    with a bounded 20-second request timeout so requests never hang.
    """
    from google import genai
    from google.genai import types

    clean_key = api_key.strip()
    return genai.Client(
        vertexai=False,
        api_key=clean_key,
        http_options=types.HttpOptions(timeout=15000),
    )


def _classify_key_error(raw_err: str) -> tuple[bool, float]:
    """Return (should_switch_key_immediately, cooldown_seconds)."""
    upper = raw_err.upper()
    if any(tok in upper for tok in ("429", "RESOURCE_EXHAUSTED", "QUOTA", "RATE_LIMIT")):
        return True, 120.0
    if any(tok in upper for tok in ("401", "403", "PERMISSION_DENIED", "API_KEY_INVALID", "API KEY NOT VALID", "BILLING")):
        return True, 300.0
    return False, 0.0


async def generate_content_with_failover(
    *,
    contents: Any,
    config: Any = None,
    explicit_key: str | None = None,
    explicit_model: str | None = None,
    max_total_seconds: float = 45.0,
) -> tuple[Any, str, int]:
    """
    Execute client.models.generate_content with automatic multi-key failover (up to 10 keys),
    automatic model fallback, and a strict wall-clock deadline so user requests never hang.
    Returns (response, model_used, key_slot_1based).
    """
    all_keys = resolve_gemini_api_keys(explicit_key)
    keys = ordered_gemini_api_keys(explicit_key)
    if not keys:
        raise ValueError(
            "Chưa cấu hình GEMINI_API_KEY. Vui lòng thiết lập khóa Google Gemini API trong backend/.env để sử dụng AI."
        )

    candidate_models = build_candidate_models(explicit_model)
    attempt_errors: list[str] = []
    last_exc: Exception | None = None
    deadline = time.monotonic() + max(10.0, float(max_total_seconds))

    for key_idx, api_key in enumerate(keys):
        if key_idx > 0 and time.monotonic() >= deadline:
            break
        key_slot = (all_keys.index(api_key) + 1) if api_key in all_keys else 1
        client = create_gemini_client(api_key)
        key_failed_all_models = True
        # When multiple keys exist, try at most 2 models per key before failing over to a fresh key
        models_for_key = candidate_models[:2] if len(keys) > 1 else candidate_models

        for m_idx, model_name in enumerate(models_for_key):
            if (key_idx > 0 or m_idx > 0) and time.monotonic() >= deadline:
                key_failed_all_models = False
                break
            try:
                kwargs: dict[str, Any] = {"model": model_name, "contents": contents}
                if config is not None:
                    kwargs["config"] = config
                remaining_budget = max(3.0, min(16.0, deadline - time.monotonic()))
                resp = await asyncio.wait_for(
                    asyncio.to_thread(client.models.generate_content, **kwargs),
                    timeout=remaining_budget,
                )
                mark_gemini_key_healthy(api_key)
                return resp, model_name, key_slot
            except Exception as exc:
                last_exc = exc
                raw_err = "TimeoutError" if isinstance(exc, asyncio.TimeoutError) else str(exc)
                attempt_errors.append(f"key#{key_slot}/{model_name}: {raw_err}")
                switch_key, cooldown_sec = _classify_key_error(raw_err)
                if switch_key:
                    mark_gemini_key_cooldown(api_key, cooldown_sec)
                    logger.warning(
                        "Gemini API key #%d/%d hit quota/auth error on %s -> switching to next key (cooldown %.0fs): %s",
                        key_slot,
                        len(all_keys),
                        model_name,
                        cooldown_sec,
                        raw_err[:180],
                    )
                    key_failed_all_models = False
                    break
                logger.warning(
                    "Gemini model %s failed on key #%d/%d: %s",
                    model_name,
                    key_slot,
                    len(all_keys),
                    raw_err[:180],
                )

        if key_failed_all_models:
            mark_gemini_key_cooldown(api_key, 20.0)

    combined = " | ".join(attempt_errors)
    if "403" in combined or "PERMISSION_DENIED" in combined or "API_KEY_INVALID" in combined:
        friendly = f"Tất cả {len(keys)} khóa Google Gemini API đều chưa hợp lệ hoặc chưa được cấp quyền (403)."
    elif "429" in combined or "RESOURCE_EXHAUSTED" in combined or "QUOTA" in combined:
        friendly = f"Tất cả {len(keys)} khóa Google Gemini API đều đang hết hạn mức gọi (429). Vui lòng thử lại sau ít phút."
    elif "503" in combined or "504" in combined or "UNAVAILABLE" in combined or "Timeout" in combined:
        friendly = "Máy chủ Google Gemini đang quá tải tạm thời trên toàn bộ khóa API (503). Vui lòng thử lại sau ít giây."
    else:
        friendly = "Không thể đọc chứng từ tự động qua Google Gemini Vision. Vui lòng kiểm tra độ rõ của ảnh hoặc thử lại."
    raise RuntimeError(friendly) from last_exc
