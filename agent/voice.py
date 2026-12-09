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

_SPOKEN_NUM_MAP: dict[str, int] = {
    "một": 1,
    "hai": 2,
    "ba": 3,
    "bốn": 4,
    "tư": 4,
    "năm": 5,
    "lăm": 5,
    "sáu": 6,
    "bảy": 7,
    "tám": 8,
    "chín": 9,
    "mười": 10,
    "chục": 10,
    "mười một": 11,
    "mười hai": 12,
    "mười lăm": 15,
    "hai mươi": 20,
    "hai chục": 20,
    "ba mươi": 30,
    "năm mươi": 50,
}

_UNIT_CANONICAL: dict[str, str] = {
    "ký": "kg",
    "kí": "kg",
    "ki lô": "kg",
    "kilo": "kg",
}

_GENERIC_UNITS_PATTERN = (
    r"(?:tô|ly|kg|ký|kí|ki\s*lô|kilo|thùng|gói|cái|chiếc|suất|phần|ổ|bao|hộp|lon|lốc|bịch|túi|két)"
)
_NUM_WORDS_PATTERN = "|".join(sorted((re.escape(k) for k in _SPOKEN_NUM_MAP), key=len, reverse=True))


def _extract_spoken_quantity_and_unit(transcript: str) -> tuple[int, str | None, bool]:
    """Extract dynamic quantity, unit (ĐVT), and unit-price intent from Vietnamese voice text."""
    low = transcript.lower()
    is_unit_price = bool(
        re.search(
            rf"/\s*(?:{_GENERIC_UNITS_PATTERN}|chai)\b|(?:đơn giá|mỗi\s+(?:{_GENERIC_UNITS_PATTERN}|chai))\b",
            low,
        )
    )

    m_generic = re.search(
        rf"(?<!\d)(\d+|{_NUM_WORDS_PATTERN})\s*({_GENERIC_UNITS_PATTERN})(?=$|[\s,.;:!?/()])",
        low,
    )
    if m_generic:
        raw_qty = m_generic.group(1).strip()
        raw_unit = re.sub(r"\s+", " ", m_generic.group(2).strip())
        qty = int(raw_qty) if raw_qty.isdigit() else _SPOKEN_NUM_MAP.get(raw_qty, 1)
        unit = _UNIT_CANONICAL.get(raw_unit, raw_unit)
        return max(qty, 1), unit, is_unit_price

    # Only treat "chai" as bottle unit when followed by beverage/goods words (never "2 chai" money slang)
    m_chai = re.search(
        rf"(?<!\d)(\d+|{_NUM_WORDS_PATTERN})\s*(chai)\s+(?:bia|nước|dầu|mắm|tương|rượu|sữa|trà)\b",
        low,
    )
    if m_chai:
        raw_qty = m_chai.group(1).strip()
        qty = int(raw_qty) if raw_qty.isdigit() else _SPOKEN_NUM_MAP.get(raw_qty, 1)
        return max(qty, 1), "chai", is_unit_price

    return 1, None, False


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

    qty, detected_unit, is_unit_price = _extract_spoken_quantity_and_unit(transcript)
    if is_unit_price and qty > 1:
        unit_price = parsed_amount
        amount = parsed_amount * qty
    else:
        amount = parsed_amount
        unit_price = amount // max(qty, 1)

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

    if any(k in norm for k in ["cho thue mat bang", "cho thue nha", "thue mat bang", "cho thue tai san", "cho thue kho", "cho thue kiot"]):
        items.append(
            Item(
                name="Cho thuê mặt bằng / tài sản",
                unit=detected_unit or "tháng",
                quantity=qty,
                unit_price_vnd=unit_price,
                line_total_vnd=amount,
            )
        )
        counterparty = "Khách thuê mặt bằng / tài sản" if tx_type == "revenue" else "Chủ cho thuê mặt bằng"
        category = "dich_vu" if tx_type == "revenue" else "chi_phi_van_hanh"
        tax_group = "cho_thue_tai_san" if tx_type == "revenue" else "khong_tinh_thue"
    elif matched_dialect_item:
        item_raw_name, meta = matched_dialect_item
        items.append(
            Item(
                name=item_raw_name.title(),
                unit=detected_unit or "Đơn vị",
                quantity=qty,
                unit_price_vnd=unit_price,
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
            "Nhà cung cấp nguyên liệu"
            if tx_type == "expense"
            else ("Khách ăn uống tại quán" if category == "an_uong" else "Khách hàng mua hàng trực tiếp")
        )
    elif re.search(r"(?:^|\s)(?:mi quang|bun bo|to mi|to bun|ca phe|nuoc mia)(?:\s|$)", norm) or re.search(r"\b\d+\s+to\b", norm):
        items.append(
            Item(
                name="Mì Quảng" if "mi quang" in norm or "to" in norm else "Đồ uống / Ăn uống",
                unit=detected_unit or ("tô" if "to" in low else "Đơn vị"),
                quantity=qty,
                unit_price_vnd=unit_price,
                line_total_vnd=amount,
            )
        )
        counterparty = "Khách ăn sáng tại quán (Đà Nẵng)"
        category = "an_uong"
        tax_group = "san_xuat_van_tai_an_uong" if tx_type == "revenue" else "khong_tinh_thue"
    elif "don hang" in norm or "ban le" in norm or "tap hoa" in norm:
        items.append(
            Item(
                name="Đơn hàng bán lẻ / thương mại",
                unit=detected_unit or "Đơn vị",
                quantity=qty,
                unit_price_vnd=unit_price,
                line_total_vnd=amount,
            )
        )
        counterparty = "Khách hàng mua hàng trực tiếp"
    elif "dich vu" in norm or "thiet ke" in norm or "in an" in norm:
        items.append(
            Item(
                name="Dịch vụ doanh nghiệp",
                unit=detected_unit or "Đơn vị",
                quantity=qty,
                unit_price_vnd=unit_price,
                line_total_vnd=amount,
            )
        )
        counterparty = "Khách hàng doanh nghiệp (B2B)"
        category = "dich_vu"
        tax_group = "dich_vu_xay_dung" if tx_type == "revenue" else "khong_tinh_thue"
    elif "nguyen lieu" in norm or re.search(r"(?:^|\s)(?:bia|hang)(?:\s|$)", norm) or detected_unit is not None:
        items.append(
            Item(
                name="Nhập hàng hóa / nguyên vật liệu" if tx_type == "expense" else "Bán hàng hóa / dịch vụ",
                unit=detected_unit or "Đơn vị",
                quantity=qty,
                unit_price_vnd=unit_price,
                line_total_vnd=amount,
            )
        )
        counterparty = "Nhà phân phối nguyên vật liệu" if tx_type == "expense" else "Khách hàng mua hàng trực tiếp"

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
    from agent.client import generate_content_with_failover, resolve_gemini_api_keys

    has_keys = bool(resolve_gemini_api_keys(settings.gemini_api_key))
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
        if has_keys and spoken_text:
            try:
                from google.genai import types

                resp, _model_used, _key_slot = await generate_content_with_failover(
                    contents=[
                        f"{prompt_with_date}\n\nCâu nói của người dùng (gán nguyên văn vào transcript):\n\"{spoken_text}\""
                    ],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=ExtractionResult,
                        temperature=0.0,
                    ),
                    explicit_key=settings.gemini_api_key,
                    explicit_model=settings.gemini_model,
                    operation="voice",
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
                pass
        return _parse_vietnamese_transcript(spoken_text, reference_date=today_iso)

    if len(doc.data) > 128:
        if not has_keys:
            raise ValueError(
                "Chưa cấu hình GEMINI_API_KEY để giải mã tệp âm thanh. Vui lòng thiết lập khóa Google Gemini API hoặc nhập bằng câu lệnh giọng nói văn bản."
            )
        from google.genai import types

        resp, _model_used, _key_slot = await generate_content_with_failover(
            contents=[
                types.Part.from_bytes(data=doc.data, mime_type=doc.mime_type or "audio/webm"),
                prompt_with_date,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=ExtractionResult,
                temperature=0.0,
            ),
            explicit_key=settings.gemini_api_key,
            explicit_model=settings.gemini_model,
            operation="voice",
        )
        return (
            resp.parsed
            if isinstance(resp.parsed, ExtractionResult)
            else ExtractionResult.model_validate(json.loads(resp.text))
        )

    raise ValueError("Không thể trích xuất dữ liệu âm thanh trống.")
