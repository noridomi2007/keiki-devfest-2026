from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from pathlib import Path
from agent.schemas import (
    AgentSettings,
    DocumentRef,
    ExtractionResult,
)

logger = logging.getLogger(__name__)
PROMPTS_DIR = Path(__file__).parent / "prompts"


def _load_prompt(name: str) -> str:
    path = PROMPTS_DIR / name
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "Hãy trích xuất thông tin chứng từ kế toán hộ kinh doanh Việt Nam theo đúng JSON schema."


def _parse_extraction_response(resp: object) -> ExtractionResult:
    parsed = getattr(resp, "parsed", None)
    if isinstance(parsed, ExtractionResult):
        return parsed
    raw_text = (getattr(resp, "text", None) or "").strip()
    if not raw_text:
        raise ValueError("Google Gemini không trả về dữ liệu trích xuất hợp lệ cho ảnh này. Vui lòng thử chụp rõ hơn.")
    if raw_text.startswith("```"):
        raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE | re.DOTALL).strip()
    return ExtractionResult.model_validate(json.loads(raw_text))


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp.{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


async def extract_from_image(doc: DocumentRef, settings: AgentSettings) -> ExtractionResult:
    """Call Google Gemini Multimodal API (google-genai) with Structured Outputs."""
    from datetime import datetime, timedelta, timezone
    from agent.client import generate_content_with_failover, resolve_gemini_api_keys, resolve_gemini_model

    today_iso = settings.reference_date or datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d")
    resolved_model = resolve_gemini_model(settings.gemini_model)
    base_prompt = _load_prompt("extract_receipt.vi.md")
    prompt_hash = hashlib.sha256(base_prompt.encode("utf-8")).hexdigest()[:12]

    cache_path: Path | None = None
    if settings.cache_dir and doc.sha256:
        cache_key = hashlib.sha256(
            f"{doc.sha256}:{doc.preset_hint or ''}:{resolved_model}:{today_iso}:{prompt_hash}".encode("utf-8")
        ).hexdigest()
        cache_path = Path(settings.cache_dir) / f"{cache_key}.json"
        if cache_path.exists():
            try:
                raw_cached = await asyncio.to_thread(cache_path.read_text, encoding="utf-8")
                return ExtractionResult.model_validate_json(raw_cached)
            except Exception as exc:
                logger.warning("Extraction cache read failed (%s), bypassing cache: %s", cache_path.name, exc)

    if not resolve_gemini_api_keys(settings.gemini_api_key):
        raise ValueError(
            "Chưa cấu hình GEMINI_API_KEY. Vui lòng thiết lập khóa Google Gemini API trong cấu hình hệ thống để đọc ảnh chứng từ."
        )

    from google.genai import types

    system_prompt = (
        f"{base_prompt}\n\n"
        f"Ngày hiện tại tham chiếu (dùng năm/ngày này nếu chứng từ chỉ ghi ngày/tháng hoặc 'Hôm nay'): {today_iso}."
    )
    resp, _model_used, _key_slot = await generate_content_with_failover(
        contents=[
            types.Part.from_bytes(data=doc.data, mime_type=doc.mime_type),
            "Hãy đọc chứng từ trong ảnh và trích xuất JSON đúng schema ExtractionResult.",
        ],
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=ExtractionResult,
            temperature=0.0,
        ),
        explicit_key=settings.gemini_api_key,
        explicit_model=settings.gemini_model,
        operation="vision",
    )
    result = _parse_extraction_response(resp)
    if cache_path is not None:
        try:
            await asyncio.to_thread(_atomic_write_text, cache_path, result.model_dump_json(indent=2))
        except Exception as exc:
            logger.warning("Extraction cache write warning: %s", exc)
    return result
