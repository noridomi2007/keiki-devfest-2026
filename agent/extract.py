from __future__ import annotations

import asyncio
import hashlib
import json
import logging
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


async def extract_from_image(doc: DocumentRef, settings: AgentSettings) -> ExtractionResult:
    """Call Google Gemini Multimodal API (google-genai) with Structured Outputs."""
    if settings.cache_dir and doc.sha256:
        cache_key = hashlib.sha256(f"{doc.sha256}:{doc.preset_hint or ''}".encode("utf-8")).hexdigest()
        cache_path = Path(settings.cache_dir) / f"{cache_key}.json"
        if cache_path.exists():
            return ExtractionResult.model_validate_json(cache_path.read_text(encoding="utf-8"))

    from agent.client import build_candidate_models, create_gemini_client, resolve_gemini_api_key

    api_key = resolve_gemini_api_key(settings.gemini_api_key)
    if not api_key:
        raise ValueError(
            "Chưa cấu hình GEMINI_API_KEY. Vui lòng thiết lập khóa Google Gemini API trong backend/.env hoặc cấu hình hệ thống để đọc ảnh chứng từ."
        )

    from google.genai import types

    prompt_text = _load_prompt("extract_receipt.vi.md")
    client = create_gemini_client(api_key)
    candidate_models = build_candidate_models(settings.gemini_model)
    attempt_errors: list[str] = []
    for attempt, model_name in enumerate(candidate_models):
        try:
            resp = await asyncio.to_thread(
                client.models.generate_content,
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=doc.data, mime_type=doc.mime_type),
                    prompt_text,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ExtractionResult,
                    temperature=0.0,
                ),
            )
            result = (
                resp.parsed
                if isinstance(resp.parsed, ExtractionResult)
                else ExtractionResult.model_validate(json.loads(resp.text))
            )
            if settings.cache_dir and doc.sha256:
                cache_key = hashlib.sha256(f"{doc.sha256}:{doc.preset_hint or ''}".encode("utf-8")).hexdigest()
                cache_path = Path(settings.cache_dir) / f"{cache_key}.json"
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
            return result
        except Exception as exc:
            raw_err = str(exc)
            attempt_errors.append(f"{model_name}: {raw_err}")
            logger.warning("Gemini Vision attempt failed (%s): %s", model_name, raw_err[:240])
            if attempt == len(candidate_models) - 1:
                combined = " | ".join(attempt_errors)
                if "403" in combined or "PERMISSION_DENIED" in combined or "API_KEY_INVALID" in combined:
                    friendly = "Khóa Google Gemini API chưa hợp lệ hoặc chưa được cấp quyền (403)."
                elif "429" in combined or "RESOURCE_EXHAUSTED" in combined:
                    friendly = "Hệ thống Google Gemini API đang vượt hạn mức gọi (429). Vui lòng thử lại sau ít giây."
                elif "503" in combined or "504" in combined or "UNAVAILABLE" in combined or "Timeout" in combined:
                    friendly = "Máy chủ Google Gemini Vision đang quá tải tạm thời (503). Vui lòng thử lại sau ít giây."
                else:
                    friendly = "Không thể đọc chứng từ tự động qua Google Gemini Vision. Vui lòng kiểm tra độ rõ của ảnh hoặc thử lại."
                raise RuntimeError(friendly) from exc
    raise RuntimeError("Không thể trích xuất chứng từ qua Google Gemini Vision.")
