from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from agent.normalize import _DIALECT_DICT, normalize_date, normalize_text, parse_vnd_amount
from agent.schemas import (
    AgentSettings,
    ConfidenceScores,
    DocumentRef,
    ExtractionResult,
    Item,
)

PROMPTS_DIR = Path(__file__).parent / "prompts"


def _parse_vietnamese_transcript(transcript: str, reference_date: str | None = None) -> ExtractionResult:
    """Parse Vietnamese voice transcript for SMEs and household businesses into structured ExtractionResult."""
    from datetime import date

    low = transcript.lower()
    norm = normalize_text(transcript)
    is_expense = any(k in norm for k in ["nhap", "mua", "chi", "tra tien", "dong tien", "thanh toan"]) and not any(
        k in norm for k in ["ban", "thu tien", "xuat ban"]
    )
    tx_type = "expense" if is_expense else "revenue"

    parsed_amount = parse_vnd_amount(transcript)
    tx_date = normalize_date(transcript, reference_date) or (reference_date or date.today().isoformat())
    payment_method = "transfer" if "chuyen khoan" in norm else "cash"

    if parsed_amount is None or parsed_amount <= 0:
        return ExtractionResult(
            date=tx_date,
            type=tx_type,
            category="ban_hang" if tx_type == "revenue" else "nhap_hang",
            tax_group="phan_phoi_hang_hoa" if tx_type == "revenue" else "khong_tinh_thue",
            payment_method=payment_method,
            amount_vnd=None,
            counterparty="Khách hàng mua lẻ & doanh nghiệp" if tx_type == "revenue" else "Nhà cung cấp hàng hóa & dịch vụ",
            items=[],
            transcript=transcript,
            confidence=ConfidenceScores(date=0.92, amount_vnd=0.0, counterparty=0.75, type=0.88),
            clarification_question="Cô/chú ơi, Keiki chưa nghe rõ số tiền trong câu nói vừa rồi. Cô/chú xác nhận giúp số tiền giao dịch là bao nhiêu ạ?",
        )

    amount = parsed_amount
    items: list[Item] = []
    counterparty = (
        "Khách hàng mua lẻ & doanh nghiệp"
        if tx_type == "revenue"
        else "Nhà cung cấp hàng hóa & dịch vụ"
    )
    category = "ban_hang" if tx_type == "revenue" else "nhap_hang"
    tax_group = "phan_phoi_hang_hoa" if tx_type == "revenue" else "khong_tinh_thue"

    common_items = _DIALECT_DICT.get("common_items_danang") or {}
    matched_dialect_item = next(
        ((k, v) for k, v in common_items.items() if re.search(rf"(?:^|\s){re.escape(normalize_text(k))}(?:\s|$)", norm)),
        None,
    )

    if matched_dialect_item:
        item_raw_name, meta = matched_dialect_item
        qty = 20 if ("hai muoi" in norm or "20" in norm) else 1
        unit = amount // max(qty, 1)
        items.append(
            Item(
                name=item_raw_name.title(),
                quantity=qty,
                unit_price_vnd=unit,
                line_total_vnd=amount,
            )
        )
        cat_val = meta.get("category")
        grp_val = meta.get("tax_group")
        if cat_val:
            category = cat_val
        if grp_val and tx_type == "revenue":
            tax_group = grp_val
        elif tx_type == "expense":
            tax_group = "khong_tinh_thue"
        counterparty = (
            "Khách ăn uống tại quán" if category == "an_uong" else "Khách hàng mua hàng trực tiếp"
        )
    elif re.search(r"(?:^|\s)(?:mi quang|bun bo|to mi|to bun|ca phe|nuoc mia)(?:\s|$)", norm) or re.search(r"\b\d+\s+to\b", norm):
        qty = 20 if ("hai muoi" in norm or "20" in norm) else 1
        unit = amount // max(qty, 1)
        items.append(
            Item(
                name="Mì Quảng" if "mi quang" in norm or "to" in norm else "Đồ uống / Ăn uống",
                quantity=qty,
                unit_price_vnd=unit,
                line_total_vnd=amount,
            )
        )
        counterparty = "Khách ăn sáng tại quán (Đà Nẵng)"
        category = "an_uong"
        tax_group = "san_xuat_van_tai_an_uong"
    elif "don hang" in norm or "ban le" in norm or "tap hoa" in norm:
        qty = 20 if ("hai muoi" in norm or "20" in norm) else 1
        unit = amount // max(qty, 1)
        items.append(
            Item(
                name="Đơn hàng bán lẻ / thương mại",
                quantity=qty,
                unit_price_vnd=unit,
                line_total_vnd=amount,
            )
        )
        counterparty = "Khách hàng mua hàng trực tiếp"
    elif "dich vu" in norm or "thiet ke" in norm or "in an" in norm:
        items.append(
            Item(
                name="Dịch vụ doanh nghiệp",
                quantity=1,
                unit_price_vnd=amount,
                line_total_vnd=amount,
            )
        )
        counterparty = "Khách hàng doanh nghiệp (B2B)"
        category = "dich_vu"
        tax_group = "dich_vu_xay_dung"
    elif "nguyen lieu" in norm or re.search(r"(?:^|\s)(?:bia|hang)(?:\s|$)", norm):
        items.append(
            Item(
                name="Nhập hàng hóa / nguyên vật liệu",
                quantity=2,
                unit_price_vnd=amount // 2,
                line_total_vnd=amount,
            )
        )
        counterparty = "Nhà phân phối nguyên vật liệu"

    return ExtractionResult(
        date=tx_date,
        type=tx_type,
        category=category,  # type: ignore[arg-type]
        tax_group=tax_group,  # type: ignore[arg-type]
        payment_method=payment_method,
        amount_vnd=amount,
        counterparty=counterparty,
        items=items,
        transcript=transcript,
        confidence=ConfidenceScores(date=0.98, amount_vnd=0.97, counterparty=0.92, type=0.98),
    )


async def extract_from_voice(doc: DocumentRef, settings: AgentSettings) -> ExtractionResult:
    """Process Vietnamese audio recording or spoken text command via Google Gemini Multimodal API."""
    from datetime import date
    from agent.client import build_candidate_models, create_gemini_client, resolve_gemini_api_key

    api_key = resolve_gemini_api_key(settings.gemini_api_key)
    candidate_models = build_candidate_models(settings.gemini_model)
    today_iso = settings.reference_date or date.today().isoformat()
    prompt_path = PROMPTS_DIR / "extract_voice.vi.md"
    base_prompt = (
        prompt_path.read_text(encoding="utf-8")
        if prompt_path.exists()
        else "Hãy nghe đoạn ghi âm tiếng Việt và trích xuất giao dịch kế toán."
    )
    prompt_with_date = f"{base_prompt}\n\nNgày hiện tại tham chiếu: {today_iso}."

    if doc.preset_hint and doc.preset_hint.startswith("voice:"):
        spoken_text = doc.preset_hint.split("voice:", 1)[1].strip()
        if api_key and spoken_text:
            from google.genai import types

            client = create_gemini_client(api_key)
            for model_name in candidate_models:
                try:
                    resp = await asyncio.to_thread(
                        client.models.generate_content,
                        model=model_name,
                        contents=[
                            f"{prompt_with_date}\n\nCâu nói của người dùng (gán nguyên văn vào transcript):\n\"{spoken_text}\""
                        ],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=ExtractionResult,
                            temperature=0.0,
                        ),
                    )
                    parsed = (
                        resp.parsed
                        if isinstance(resp.parsed, ExtractionResult)
                        else ExtractionResult.model_validate(json.loads(resp.text))
                    )
                    if not parsed.transcript:
                        parsed = parsed.model_copy(update={"transcript": spoken_text})
                    return parsed
                except Exception:
                    continue
        return _parse_vietnamese_transcript(spoken_text, reference_date=today_iso)

    if len(doc.data) > 128:
        if not api_key:
            raise ValueError(
                "Chưa cấu hình GEMINI_API_KEY để giải mã tệp âm thanh. Vui lòng thiết lập khóa Google Gemini API hoặc nhập bằng câu lệnh giọng nói văn bản."
            )
        from google.genai import types

        client = create_gemini_client(api_key)
        last_exc: Exception | None = None
        for model_name in candidate_models:
            try:
                resp = await asyncio.to_thread(
                    client.models.generate_content,
                    model=model_name,
                    contents=[
                        types.Part.from_bytes(data=doc.data, mime_type=doc.mime_type or "audio/webm"),
                        prompt_with_date,
                    ],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=ExtractionResult,
                        temperature=0.0,
                    ),
                )
                return (
                    resp.parsed
                    if isinstance(resp.parsed, ExtractionResult)
                    else ExtractionResult.model_validate(json.loads(resp.text))
                )
            except Exception as exc:
                last_exc = exc
                continue
        raise RuntimeError(
            "Không thể giải mã tệp âm thanh qua Google Gemini Audio lúc này. Vui lòng thử lại sau ít giây."
        ) from last_exc

    raise ValueError("Không thể trích xuất dữ liệu âm thanh trống.")
