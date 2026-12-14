from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
MAX_GEMINI_API_KEYS = 10
FALLBACK_GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.1-flash-lite",
)
_DEPRECATED_MODEL_ALIASES = {
    "gemini-2.0-flash": DEFAULT_GEMINI_MODEL,
    "models/gemini-2.0-flash": DEFAULT_GEMINI_MODEL,
    "gemini-2.5-flash": DEFAULT_GEMINI_MODEL,
    "models/gemini-2.5-flash": DEFAULT_GEMINI_MODEL,
    "gemini-2.5-flash-lite": DEFAULT_GEMINI_MODEL,
    "models/gemini-2.5-flash-lite": DEFAULT_GEMINI_MODEL,
    "gemini-3.5-flash": "gemini-3.6-flash",
    "models/gemini-3.5-flash": "gemini-3.6-flash",
}

_POOL_LOCK = threading.Lock()
_KEY_COOLDOWN_UNTIL: dict[str, float] = {}
_LAST_HEALTHY_KEY_HASH: str = ""


def _key_hash(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:24]


def _redact_api_keys(text: str, keys: list[str] | None = None) -> str:
    out = str(text or "")
    for k in keys or ():
        if k and len(k) >= 6:
            out = out.replace(k, "[REDACTED_KEY]")
    out = re.sub(r"AIza[0-9A-Za-z\-_]{16,}", "[REDACTED_KEY]", out)
    out = re.sub(r"(?i)(api[_-]?key|key)=([^&\s\"']+)", r"\1=[REDACTED_KEY]", out)
    return out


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
        # Prune expired cooldown entries
        expired = [kh for kh, until in _KEY_COOLDOWN_UNTIL.items() if until <= now]
        for kh in expired:
            _KEY_COOLDOWN_UNTIL.pop(kh, None)

        # Rotate list so last healthy key is tried first
        pos = next((i for i, k in enumerate(keys) if _key_hash(k) == _LAST_HEALTHY_KEY_HASH), -1)
        rotated = (keys[pos:] + keys[:pos]) if pos >= 0 else list(keys)

        ready = [k for k in rotated if _KEY_COOLDOWN_UNTIL.get(_key_hash(k), 0.0) <= now]
        cooling = sorted(
            [k for k in rotated if _KEY_COOLDOWN_UNTIL.get(_key_hash(k), 0.0) > now],
            key=lambda k: _KEY_COOLDOWN_UNTIL.get(_key_hash(k), 0.0),
        )
    return ready + cooling


def mark_gemini_key_cooldown(api_key: str, seconds: float) -> None:
    if not api_key or seconds <= 0:
        return
    with _POOL_LOCK:
        _KEY_COOLDOWN_UNTIL[_key_hash(api_key)] = time.monotonic() + seconds


def mark_gemini_key_healthy(api_key: str) -> None:
    global _LAST_HEALTHY_KEY_HASH
    if not api_key:
        return
    kh = _key_hash(api_key)
    with _POOL_LOCK:
        _KEY_COOLDOWN_UNTIL.pop(kh, None)
        _LAST_HEALTHY_KEY_HASH = kh


def reset_gemini_key_pool() -> None:
    """Clear in-memory cooldown state (used by tests)."""
    global _LAST_HEALTHY_KEY_HASH
    with _POOL_LOCK:
        _KEY_COOLDOWN_UNTIL.clear()
        _LAST_HEALTHY_KEY_HASH = ""


def resolve_gemini_api_key(explicit_key: str | None = None) -> str:
    """Resolve the currently preferred active Gemini API key (first healthy key in pool)."""
    keys = ordered_gemini_api_keys(explicit_key)
    return keys[0] if keys else ""


def resolve_gemini_model(explicit_model: str | None = None) -> str:
    """Resolve active Gemini model and upgrade deprecated/slow aliases automatically."""
    raw = (explicit_model or os.environ.get("GEMINI_MODEL", "") or DEFAULT_GEMINI_MODEL).strip()
    mapped = _DEPRECATED_MODEL_ALIASES.get(raw, raw)
    if mapped.startswith("models/"):
        mapped = mapped[len("models/") :]
    return _DEPRECATED_MODEL_ALIASES.get(mapped, mapped)


def build_candidate_models(explicit_model: str | None = None) -> list[str]:
    """Build ordered, deduplicated Gemini model fallback chain starting from the active model."""
    primary = resolve_gemini_model(explicit_model)
    return list(dict.fromkeys([primary, *FALLBACK_GEMINI_MODELS]))


get_candidate_models = build_candidate_models


def create_gemini_client(api_key: str) -> Any:
    """
    Create a configured google-genai Client supporting both:
    - Google AI Studio API keys (AIzaSy...)
    - Google Cloud account-bound Gemini API keys (AQ....) via generativelanguage.googleapis.com
    with a bounded 15-second request timeout so requests never hang.
    """
    from google import genai
    from google.genai import types

    clean_key = api_key.strip()
    return genai.Client(
        vertexai=False,
        api_key=clean_key,
        http_options=types.HttpOptions(timeout=15000),
    )


def _classify_key_error(raw_err: str, status_code: int | None = None) -> tuple[bool, float]:
    """Return (should_switch_key_immediately, cooldown_seconds)."""
    if status_code == 429:
        return True, 120.0
    if status_code in (401, 403):
        return True, 300.0
    upper = raw_err.upper()
    if re.search(r"\b429\b", upper) or any(tok in upper for tok in ("RESOURCE_EXHAUSTED", "QUOTA", "RATE_LIMIT")):
        return True, 120.0
    if re.search(r"\b(401|403)\b", upper) or any(
        tok in upper
        for tok in (
            "PERMISSION_DENIED",
            "UNAUTHENTICATED",
            "API_KEY_INVALID",
            "API KEY NOT VALID",
            "API_KEY_EXPIRED",
            "API_KEY_SERVICE_BLOCKED",
            "BILLING",
        )
    ):
        return True, 300.0
    return False, 0.0


def _is_non_retryable_client_error(raw_err: str, status_code: int | None = None) -> bool:
    """Return True for caller/payload errors (400 malformed input, oversized payload, bad MIME) that should fail fast."""
    upper = raw_err.upper()
    # Model- or config-specific rejections should fall back to another model rather than aborting
    if any(
        tok in upper
        for tok in (
            "MODEL",
            "NOT_FOUND",
            "404",
            "TEMPERATURE",
            "TOP_P",
            "TOP_K",
            "DEVELOPER INSTRUCTION",
            "SYSTEM_INSTRUCTION",
            "RESPONSE_SCHEMA",
        )
    ):
        return False
    if any(tok in upper for tok in ("INVALID_ARGUMENT", "REQUEST_ENTITY_TOO_LARGE", "UNSUPPORTED_MIME", "MALFORMED")):
        return True
    if status_code == 400 or re.search(r"\b400\b", upper):
        return True
    return False


def _strip_temperature_from_config(config: Any) -> Any:
    if config is None or getattr(config, "temperature", None) is None:
        return None
    copy_fn = getattr(config, "model_copy", None)
    if callable(copy_fn):
        return copy_fn(update={"temperature": None})
    try:
        import copy as _copy

        cloned = _copy.copy(config)
        setattr(cloned, "temperature", None)
        return cloned
    except Exception:
        return None


_OPERATION_ERROR_MESSAGES: dict[str, str] = {
    "vision": "Không thể đọc chứng từ tự động qua Google Gemini Vision. Vui lòng kiểm tra độ rõ của ảnh hoặc thử lại.",
    "voice": "Không thể giải mã tệp âm thanh tự động qua Google Gemini Audio. Vui lòng nói rõ hơn hoặc dùng nhập lệnh chữ.",
    "chat": "Không thể tổng hợp phản hồi qua Google Gemini AI lúc này. Vui lòng thử lại sau ít giây.",
    "report": "Không thể tạo nhận xét báo cáo qua Google Gemini AI lúc này. Hệ thống đã hiển thị tóm tắt tự động.",
}

MAX_FAILOVER_ATTEMPTS = max(12, MAX_GEMINI_API_KEYS)


async def generate_content_with_failover(
    *,
    contents: Any,
    config: Any = None,
    explicit_key: str | None = None,
    explicit_model: str | None = None,
    max_total_seconds: float = 45.0,
    operation: str = "vision",
) -> tuple[Any, str, int]:
    """
    Execute client.models.generate_content with automatic multi-key failover (up to 10 keys),
    automatic model fallback, wall-clock deadline, temperature parameter fallback,
    and fast-fail for non-retryable 400 errors.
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
    attempts_made = 0
    abort_failover = False

    for key_idx, api_key in enumerate(keys):
        if abort_failover or attempts_made >= MAX_FAILOVER_ATTEMPTS or (key_idx > 0 and time.monotonic() >= deadline):
            break
        key_slot = (all_keys.index(api_key) + 1) if api_key in all_keys else 1
        client = create_gemini_client(api_key)
        key_failed_all_models = True
        # When multiple keys exist, try at most 2 models per key before failing over to a fresh key
        models_for_key = candidate_models[:2] if len(keys) > 1 else candidate_models

        try:
            for m_idx, model_name in enumerate(models_for_key):
                if (
                    abort_failover
                    or attempts_made >= MAX_FAILOVER_ATTEMPTS
                    or ((key_idx > 0 or m_idx > 0) and time.monotonic() >= deadline)
                ):
                    key_failed_all_models = False
                    break
                attempts_made += 1
                try:
                    kwargs: dict[str, Any] = {"model": model_name, "contents": contents}
                    if config is not None:
                        kwargs["config"] = config
                    remaining_budget = max(1.0, min(16.0, deadline - time.monotonic()))
                    resp = await asyncio.wait_for(
                        asyncio.to_thread(client.models.generate_content, **kwargs),
                        timeout=remaining_budget,
                    )
                    mark_gemini_key_healthy(api_key)
                    return resp, model_name, key_slot
                except Exception as exc:
                    last_exc = exc
                    raw_err = "TimeoutError" if isinstance(exc, asyncio.TimeoutError) else _redact_api_keys(str(exc), all_keys)
                    err_code = getattr(exc, "code", None)
                    if "TEMPERATURE" in raw_err.upper() and time.monotonic() < deadline:
                        stripped_cfg = _strip_temperature_from_config(config)
                        if stripped_cfg is not None:
                            attempts_made += 1
                            try:
                                retry_budget = max(1.0, min(16.0, deadline - time.monotonic()))
                                resp = await asyncio.wait_for(
                                    asyncio.to_thread(
                                        client.models.generate_content,
                                        model=model_name,
                                        contents=contents,
                                        config=stripped_cfg,
                                    ),
                                    timeout=retry_budget,
                                )
                                mark_gemini_key_healthy(api_key)
                                return resp, model_name, key_slot
                            except Exception as exc2:
                                last_exc = exc2
                                err_code = getattr(exc2, "code", None)
                                raw_err = (
                                    "TimeoutError"
                                    if isinstance(exc2, asyncio.TimeoutError)
                                    else _redact_api_keys(str(exc2), all_keys)
                                )
                    attempt_errors.append(f"key#{key_slot}/{model_name}: {raw_err}")
                    switch_key, cooldown_sec = _classify_key_error(raw_err, status_code=err_code)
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

                    if _is_non_retryable_client_error(raw_err, status_code=err_code):
                        logger.warning(
                            "Gemini non-retryable client error on key #%d/%d %s -> failing fast: %s",
                            key_slot,
                            len(all_keys),
                            model_name,
                            raw_err[:180],
                        )
                        key_failed_all_models = False
                        abort_failover = True
                        break

                    logger.warning(
                        "Gemini model %s failed on key #%d/%d: %s",
                        model_name,
                        key_slot,
                        len(all_keys),
                        raw_err[:180],
                    )
        finally:
            close_fn = getattr(client, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

        if key_failed_all_models and not abort_failover:
            mark_gemini_key_cooldown(api_key, 20.0)

    # Classify final user message using dominant / terminal failure category (never leak raw key material)
    last_err_upper = (attempt_errors[-1] if attempt_errors else "").upper()
    all_auth_fail = bool(attempt_errors) and all(
        any(
            tok in e.upper()
            for tok in ("401", "403", "PERMISSION_DENIED", "UNAUTHENTICATED", "API_KEY_INVALID", "API KEY NOT VALID", "API_KEY_EXPIRED", "BILLING")
        )
        for e in attempt_errors
    )
    any_quota = any(
        any(tok in e.upper() for tok in ("429", "RESOURCE_EXHAUSTED", "QUOTA", "RATE_LIMIT"))
        for e in attempt_errors
    )
    any_overloaded = any(
        any(tok in e.upper() for tok in ("503", "504", "UNAVAILABLE", "TIMEOUT"))
        for e in attempt_errors
    )
    if all_auth_fail:
        friendly = f"Tất cả {len(keys)} khóa Google Gemini API đều chưa hợp lệ hoặc chưa được cấp quyền (401/403)."
    elif any_quota or any(tok in last_err_upper for tok in ("429", "RESOURCE_EXHAUSTED", "QUOTA", "RATE_LIMIT")):
        friendly = f"Tất cả {len(keys)} khóa Google Gemini API đều đang hết hạn mức gọi (429). Vui lòng thử lại sau ít phút."
    elif any_overloaded:
        friendly = "Máy chủ Google Gemini đang quá tải tạm thời trên toàn bộ khóa API (503). Vui lòng thử lại sau ít giây."
    elif any(tok in last_err_upper for tok in ("401", "403", "PERMISSION_DENIED", "UNAUTHENTICATED", "API_KEY_INVALID", "BILLING")):
        friendly = f"Khóa Google Gemini API chưa hợp lệ hoặc chưa được cấp quyền (401/403)."
    else:
        friendly = _OPERATION_ERROR_MESSAGES.get(operation, _OPERATION_ERROR_MESSAGES["vision"])
    raise RuntimeError(friendly)
