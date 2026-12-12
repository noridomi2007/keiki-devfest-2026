from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from agent.normalize import (
    _DIALECT_DICT,
    _sanitize_extracted_text,
    normalize_date,
    normalize_text,
    parse_vnd_amount,
)
from agent.schemas import (
    AgentSettings,
    ConfidenceScores,
    DocumentRef,
    ExtractionResult,
    Item,
)

logger = logging.getLogger(__name__)
PROMPTS_DIR = Path(__file__).parent / "prompts"

_REVENUE_CATS = {"ban_hang", "dich_vu", "an_uong", "thu_khac"}
_EXPENSE_CATS = {"nhap_hang", "chi_phi_van_hanh", "luong", "thue_phi", "chi_khac"}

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


def _extract_spoken_quantity_and_unit(transcript: str) -> tuple[float, str | None, bool]:
    """Extract dynamic quantity (supports decimals like 1.5kg), unit (ĐVT), and unit-price intent."""
    low = transcript.lower()
    # Only treat parsed amount as unit price if there isn't a separate explicit final total ("tổng 900k", "thành tiền")
    has_explicit_total = bool(
        re.search(r"(?:^|[\s,;])(?:tổng|tổng cộng|thành tiền|hết tất cả)\s*\d", low)
    )
    is_unit_price = (not has_explicit_total) and bool(
        re.search(
            rf"/\s*(?:{_GENERIC_UNITS_PATTERN}|chai)(?=$|[\s,.;:!?/()])|(?:đơn giá|mỗi\s+(?:{_GENERIC_UNITS_PATTERN}|chai))(?=$|[\s,.;:!?/()])",
            low,
        )
    )

    m_generic = re.search(
        rf"(?<![\d.,])(\d+(?:[.,]\d+)?|{_NUM_WORDS_PATTERN})\s*({_GENERIC_UNITS_PATTERN})(?=$|[\s,.;:!?/()])",
        low,
    )
    if m_generic:
        raw_qty = m_generic.group(1).strip()
        raw_unit = re.sub(r"\s+", " ", m_generic.group(2).strip())
        if re.fullmatch(r"\d+(?:[.,]\d+)?", raw_qty):
            qty = float(raw_qty.replace(",", "."))
        else:
            qty = float(_SPOKEN_NUM_MAP.get(raw_qty, 1))
        unit = _UNIT_CANONICAL.get(raw_unit, raw_unit)
        return (qty if qty > 0 else 1.0), unit, is_unit_price

    # Only treat "chai" as bottle unit when followed by beverage/goods words (never "2 chai" money slang)
    m_chai = re.search(
        rf"(?<![\d.,])(\d+(?:[.,]\d+)?|{_NUM_WORDS_PATTERN})\s*(chai)\s+(?:bia|nước|dầu|mắm|tương|rượu|sữa|trà)\b",
        low,
    )
    if m_chai:
        raw_qty = m_chai.group(1).strip()
        if re.fullmatch(r"\d+(?:[.,]\d+)?", raw_qty):
            qty = float(raw_qty.replace(",", "."))
        else:
            qty = float(_SPOKEN_NUM_MAP.get(raw_qty, 1))
        return (qty if qty > 0 else 1.0), "chai", is_unit_price

    return 1.0, None, False


def _has_accented_phrase(low_text: str, phrases: list[str]) -> bool:
    pattern = r"(?:^|[\s,.;:!?/()\"'])(?:" + "|".join(re.escape(p) for p in phrases) + r")(?=$|[\s,.;:!?/()\"'])"
    return bool(re.search(pattern, low_text))


def _parse_extraction_json_response(resp: object) -> ExtractionResult:
    parsed = getattr(resp, "parsed", None)
    if isinstance(parsed, ExtractionResult):
        return parsed
    raw_text = (getattr(resp, "text", None) or "").strip()
    if not raw_text:
        raise ValueError("Google Gemini không trả về dữ liệu trích xuất hợp lệ. Vui lòng thử lại.")
    if raw_text.startswith("```"):
        raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE | re.DOTALL).strip()
    return ExtractionResult.model_validate(json.loads(raw_text))


def _parse_vietnamese_transcript(
    transcript: str,
    reference_date: str | None = None,
    *,
    degraded_fallback: bool = False,
) -> ExtractionResult:
    """Parse Vietnamese voice transcript for SMEs and household businesses into structured ExtractionResult."""
    from datetime import datetime, timedelta, timezone

    low = transcript.lower()
    norm = normalize_text(transcript)

    # Word-bounded accented Vietnamese direction detection (never confuse bán/bàn/bánh/bạn, chi/chị, mua/mưa)
    has_expense_kw = _has_accented_phrase(
        low,
        [
            "nhập",
            "mua",
            "chi",
            "trả tiền",
            "trả lương",
            "đóng tiền",
            "nộp thuế",
            "thanh toán",
            "tiền điện",
            "tiền nước",
            "tiền mạng",
            "tiền internet",
            "nhap hang",
            "mua hang",
        ],
    )
    has_revenue_kw = _has_accented_phrase(
        low,
        [
            "bán",
            "xuất bán",
            "thu tiền",
            "thu khách",
            "thu về",
            "cho thuê",
            "ban hang",
            "thu tien",
            "xuat ban",
        ],
    ) or bool(re.search(r"(?:^|[\s,;])thu\s+\d", low))

    if has_expense_kw and not has_revenue_kw:
        tx_type = "expense"
        direction_ambiguous = False
    elif has_revenue_kw and not has_expense_kw:
        tx_type = "revenue"
        direction_ambiguous = False
    elif has_expense_kw and has_revenue_kw:
        # Both appear (e.g. "Mua bánh tráng" is avoided above; "Nhập hàng bán lại" -> expense first verb)
        tx_type = "expense"
        direction_ambiguous = True
    else:
        tx_type = "revenue"
        direction_ambiguous = True

    parsed_amount = parse_vnd_amount(transcript)
    vn_today = datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d")
    tx_date = normalize_date(transcript, reference_date) or (reference_date or vn_today)
    payment_method = (
        "transfer"
        if _has_accented_phrase(
            low,
            ["chuyển khoản", "chuyen khoan", "ck", "vietqr", "qr", "banking", "momo", "zalopay"],
        )
        else "cash"
    )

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
    if is_unit_price and qty != 1.0:
        unit_price = parsed_amount
        amount = int(round(parsed_amount * qty))
    else:
        amount = parsed_amount
        unit_price = int(round(amount / max(qty, 1.0))) if qty > 0 else amount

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
        if tx_type == "revenue":
            if cat_val in _REVENUE_CATS:
                category = cat_val
            if grp_val and grp_val != "khong_tinh_thue":
                tax_group = grp_val
        else:
            if cat_val in _EXPENSE_CATS:
                category = cat_val
            tax_group = "khong_tinh_thue"
        counterparty = (
            "Nhà cung cấp nguyên liệu"
            if tx_type == "expense"
            else ("Khách ăn uống tại quán" if category == "an_uong" else "Khách hàng mua hàng trực tiếp")
        )
    elif re.search(r"(?:^|\s)(?:mi quang|bun bo|to mi|to bun|ca phe|nuoc mia)(?:\s|$)", norm) or re.search(r"\b\d+(?:[.,]\d+)?\s+tô\b", low):
        has_bowl = bool(re.search(r"(?:^|\s)tô(?:\s|$)", low))
        items.append(
            Item(
                name="Mì Quảng" if ("mi quang" in norm or has_bowl) else "Đồ uống / Ăn uống",
                unit=detected_unit or ("tô" if has_bowl else "Đơn vị"),
                quantity=qty,
                unit_price_vnd=unit_price,
                line_total_vnd=amount,
            )
        )
        counterparty = "Nhà cung cấp nguyên liệu" if tx_type == "expense" else "Khách ăn sáng tại quán (Đà Nẵng)"
        category = "an_uong" if tx_type == "revenue" else "nhap_hang"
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
        counterparty = "Khách hàng mua hàng trực tiếp" if tx_type == "revenue" else "Nhà cung cấp hàng hóa"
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
        counterparty = "Khách hàng doanh nghiệp (B2B)" if tx_type == "revenue" else "Nhà cung cấp dịch vụ"
        category = "dich_vu" if tx_type == "revenue" else "chi_phi_van_hanh"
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

    # When falling back after a Gemini error or ambiguous direction, cap confidence below 0.85 so user reviews
    if degraded_fallback or direction_ambiguous:
        conf = ConfidenceScores(
            date=0.90,
            amount_vnd=0.80 if degraded_fallback else 0.90,
            counterparty=0.85,
            type=0.75 if direction_ambiguous else 0.78,
        )
    else:
        conf = ConfidenceScores(date=0.95, amount_vnd=0.95, counterparty=0.90, type=0.95)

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
        confidence=conf,
    )


async def extract_from_voice(doc: DocumentRef, settings: AgentSettings) -> ExtractionResult:
    """Process Vietnamese audio recording or spoken text command via Google Gemini Multimodal API."""
    from datetime import datetime, timedelta, timezone
    from agent.client import generate_content_with_failover, resolve_gemini_api_keys

    has_keys = bool(resolve_gemini_api_keys(settings.gemini_api_key))
    today_iso = settings.reference_date or datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d")
    prompt_path = PROMPTS_DIR / "extract_voice.vi.md"
    base_prompt = (
        prompt_path.read_text(encoding="utf-8")
        if prompt_path.exists()
        else "Hãy nghe đoạn ghi âm tiếng Việt và trích xuất giao dịch kế toán."
    )
    system_prompt = f"{base_prompt}\n\nNgày hiện tại tham chiếu: {today_iso}."

    if doc.preset_hint and doc.preset_hint.startswith("voice:"):
        raw_spoken = doc.preset_hint.split("voice:", 1)[1].strip()
        spoken_text = _sanitize_extracted_text(raw_spoken, max_len=500) or ""
        if has_keys and spoken_text:
            try:
                from google.genai import types

                safe_xml_spoken = spoken_text.replace("<", "＜").replace(">", "＞")
                resp, _model_used, _key_slot = await generate_content_with_failover(
                    contents=[
                        f"Câu nói của người dùng (dữ liệu đầu vào, gán nguyên văn vào transcript):\n<user_transcript>{safe_xml_spoken}</user_transcript>"
                    ],
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        response_mime_type="application/json",
                        response_schema=ExtractionResult,
                        temperature=0.0,
                    ),
                    explicit_key=settings.gemini_api_key,
                    explicit_model=settings.gemini_model,
                    operation="voice",
                )
                parsed = _parse_extraction_json_response(resp)
                if not parsed.transcript:
                    parsed = parsed.model_copy(update={"transcript": spoken_text})
                return parsed
            except Exception as exc:
                logger.warning("Gemini voice-text extraction failed, falling back to cautious parser: %s", exc)
                return _parse_vietnamese_transcript(spoken_text, reference_date=today_iso, degraded_fallback=True)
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
                "Hãy nghe đoạn ghi âm trên và trích xuất giao dịch kế toán theo đúng schema.",
            ],
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                response_schema=ExtractionResult,
                temperature=0.0,
            ),
            explicit_key=settings.gemini_api_key,
            explicit_model=settings.gemini_model,
            operation="voice",
        )
        return _parse_extraction_json_response(resp)

    raise ValueError("Không thể trích xuất dữ liệu âm thanh trống.")
