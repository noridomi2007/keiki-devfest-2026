from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from agent.schemas import ExtractionResult

_DIALECT_DICT_PATH = Path(__file__).resolve().parent / "data" / "central_dialect_dict.json"
try:
    _DIALECT_DICT: dict = json.loads(_DIALECT_DICT_PATH.read_text(encoding="utf-8")) if _DIALECT_DICT_PATH.exists() else {}
except Exception:
    _DIALECT_DICT = {}


VIET_NUMBERS = {
    "không": 0,
    "một": 1,
    "mốt": 1,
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
}


def normalize_text(text: str | None) -> str:
    """Lowercase, strip Vietnamese accents, remove special chars, collapse whitespace."""
    if not text:
        return ""
    s = text.strip().lower()
    s = s.replace("đ", "d")
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _parse_grouped_vnd_digits(num_text: str) -> int | None:
    """Parse standalone/embedded VND numeric string, handling optional decimal '.00' / ',00' cleanly."""
    clean = num_text.strip()
    if not clean:
        return None
    # Reject calendar dates formatted as DD.MM.YYYY (e.g. 09.12.2026)
    if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", clean):
        return None
    # Strip trailing decimal cents: "1.250.000,00" or "1,250,000.00" or "150000.00"
    m_cents = re.fullmatch(r"(\d{1,3}(?:[\.,]\d{3})+|\d+)[\.,](\d{2})", clean)
    if m_cents:
        clean = m_cents.group(1)
    digits_only = re.sub(r"[^\d]", "", clean)
    if not digits_only:
        return None
    val = int(digits_only)
    return val if val > 0 else None


def _parse_unit_number(num_raw: str) -> float:
    """Parse number before a currency multiplier, distinguishing thousands dots ('1.500k') from decimals ('1,5 tr')."""
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", num_raw):
        return float(num_raw.replace(".", ""))
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", num_raw):
        return float(num_raw.replace(",", ""))
    return float(num_raw.replace(",", "."))


def parse_vnd_amount(raw: int | float | str | None) -> int | None:
    """Parse Vietnamese currency expressions and Central dialect slang into integer VND."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, float):
        return int(round(raw)) if raw > 0 else None

    s = str(raw).strip().lower()
    if not s:
        return None

    # Clean common currency suffixes
    s_clean = re.sub(r"(?:vnđ|vnd|đồng|đ)\b", "", s).strip()
    if s_clean.endswith("đ"):
        s_clean = s_clean[:-1].strip()

    # Pure digits or dot/comma separated thousands: "1.250.000", "650,000", "150000.00"
    if re.fullmatch(r"[\d\.,\s]+", s_clean):
        return _parse_grouped_vnd_digits(s_clean)

    # Pass 1: Explicit currency units ("1,25 triệu", "1.5 tr", "3.2 củ", "6,5 xị", "600k", "1.500k", "250 ngàn")
    # Prefer the LAST explicit currency expression in a sentence (so "Bán 2 chai nước 30k" -> 30,000)
    explicit_matches = list(
        re.finditer(
            r"(?<!\d)(\d{1,3}(?:[\.,]\d{3})+|\d+(?:[\.,]\d+)?)\s*(triệu|tr|củ|xị|ngàn|nghìn|k)(?=$|[\s,.;:!?/()])(?:\s*(rưỡi|\d{1,3}(?![\d/.\-]\d)))?",
            s,
        )
    )
    if explicit_matches:
        m_unit = explicit_matches[-1]
        num_val = _parse_unit_number(m_unit.group(1))
        unit = m_unit.group(2)
        tail = m_unit.group(3)
        base_mult = {
            "triệu": 1_000_000,
            "tr": 1_000_000,
            "củ": 1_000_000,
            "xị": 100_000,
            "ngàn": 1_000,
            "nghìn": 1_000,
            "k": 1_000,
        }[unit]
        val = num_val * base_mult
        if tail == "rưỡi":
            val += 0.5 * base_mult
        elif tail and tail.isdigit() and unit in ("triệu", "tr", "củ", "xị"):
            # Only apply trailing shorthand digits after million/100k units (never eat "10" from "35k 10 tô")
            scale = base_mult // (10 ** len(tail))
            if scale >= 1:
                val += int(tail) * scale
        return int(round(val))

    # Explicit VND suffix inside a sentence (e.g. "Bán 2 chai nước 35.000đ", "Sáng nay thu khách 1.500.000 đ tiền mặt")
    explicit_dong = list(
        re.finditer(
            r"(?<!\d)(\d{1,3}(?:[\.,]\d{3})+(?:[\.,]\d{2})?|\d{3,}(?:[\.,]\d{2})?)\s*(?:vnđ|vnd|đồng|đ)(?=$|[\s,.;:!?/()])",
            s,
        )
    )
    if explicit_dong:
        val = _parse_grouped_vnd_digits(explicit_dong[-1].group(1))
        if val and val > 0:
            return val

    # Pass 2a: Compound spoken millions + hundreds ("một triệu năm trăm ngàn", "hai triệu rưỡi", "ba củ hai")
    m_spoken_million = re.search(
        r"\b(một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười)\s*(triệu|củ|xị)"
        r"(?:\s*(?:(một|hai|ba|bốn|năm|sáu|bảy|tám|chín)\s*trăm(?:\s*(rưỡi|mốt|hai|ba|bốn|tư|năm|lăm|sáu|bảy|tám|chín)(?:\s*mươi)?)?(?:\s*(?:ngàn|nghìn))?|(rưỡi|mốt|hai|ba|bốn|tư|năm|lăm|sáu|bảy|tám|chín)))?",
        s,
    )
    if m_spoken_million:
        n_val = VIET_NUMBERS[m_spoken_million.group(1)]
        u_str = m_spoken_million.group(2)
        hundreds_tok = m_spoken_million.group(3)
        tens_tok = m_spoken_million.group(4)
        tail_tok = m_spoken_million.group(5)
        mult = {"triệu": 1_000_000, "củ": 1_000_000, "xị": 100_000}[u_str]
        total = n_val * mult
        if hundreds_tok and u_str in ("triệu", "củ"):
            total += VIET_NUMBERS[hundreds_tok] * 100_000
            if tens_tok == "rưỡi":
                total += 50_000
            elif tens_tok in VIET_NUMBERS:
                total += VIET_NUMBERS[tens_tok] * 10_000
        elif tail_tok == "rưỡi":
            total += mult // 2
        elif tail_tok in VIET_NUMBERS:
            total += VIET_NUMBERS[tail_tok] * (mult // 10)
        return total

    # Pass 2b: Spoken hundreds ("bảy trăm rưỡi ngàn", "bảy trăm năm mươi nghìn", "sáu trăm tư")
    m_hundreds = re.search(
        r"\b(một|hai|ba|bốn|năm|sáu|bảy|tám|chín|\d+)\s*trăm"
        r"(?:\s*(rưỡi|mốt|hai|ba|bốn|tư|năm|lăm|sáu|bảy|tám|chín|\d+)(?:\s*mươi)?)?(?:\s*(ngàn|nghìn))?",
        s,
    )
    if m_hundreds:
        h_tok = m_hundreds.group(1)
        t_tok = m_hundreds.group(2)
        h_val = int(h_tok) if h_tok.isdigit() else VIET_NUMBERS.get(h_tok, 0)
        total_k = h_val * 100
        if t_tok == "rưỡi":
            total_k += 50
        elif t_tok:
            t_val = int(t_tok) if t_tok.isdigit() else VIET_NUMBERS.get(t_tok, 0)
            total_k += t_val * 10
        return total_k * 1000

    # Pass 2c: Spoken tens / teens of thousands ("năm mươi nghìn", "mười lăm ngàn", "hai mươi lăm nghìn")
    m_spoken_k = re.search(
        r"\b(?:(hai|ba|bốn|năm|sáu|bảy|tám|chín)\s*mươi(?:\s*(mốt|hai|ba|bốn|tư|lăm|năm|sáu|bảy|tám|chín))?"
        r"|mười(?:\s*(một|hai|ba|bốn|lăm|năm|sáu|bảy|tám|chín))?"
        r"|(một|hai|ba|bốn|năm|sáu|bảy|tám|chín))\s*(?:ngàn|nghìn)\b",
        s,
    )
    if m_spoken_k:
        if m_spoken_k.group(1):
            base_k = VIET_NUMBERS[m_spoken_k.group(1)] * 10
            if m_spoken_k.group(2):
                base_k += VIET_NUMBERS.get(m_spoken_k.group(2), 0)
            return base_k * 1000
        if m_spoken_k.group(4):
            return VIET_NUMBERS[m_spoken_k.group(4)] * 1000
        base_k = 10 + VIET_NUMBERS.get(m_spoken_k.group(3) or "", 0)
        return base_k * 1000

    # Pass 3: Ambiguous slang ("chai", "lít", "chục") ONLY when NOT followed by physical product nouns
    _PHYSICAL_NOUN_AFTER_UNIT = (
        r"(?!\s+(?:nước|dầu|bia|rượu|sữa|mắm|tương|giấm|xăng|cồn|mật|trà|cà|ngọt|suối|"
        r"trứng|quả|trái|gói|lon|hộp|bánh|cam|xoài|bắp|nem|chả|bò|gà|vịt|cá))"
    )
    m_slang_num = re.search(
        rf"(\d+(?:[\.,]\d+)?)\s*(chai|lít|chục)\b{_PHYSICAL_NOUN_AFTER_UNIT}(?:\s*(\d+|rưỡi))?",
        s,
    )
    if m_slang_num:
        num_str = m_slang_num.group(1).replace(",", ".")
        unit = m_slang_num.group(2)
        tail = m_slang_num.group(3)
        base_mult = {"chai": 1_000_000, "lít": 100_000, "chục": 10_000}[unit]
        val = float(num_str) * base_mult
        if tail == "rưỡi":
            val += 0.5 * base_mult
        elif tail and tail.isdigit():
            scale = base_mult // (10 ** len(tail))
            val += int(tail) * scale
        return int(round(val))

    m_spoken_unit = re.search(
        rf"(một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười)\s*(chai|lít|chục)\b{_PHYSICAL_NOUN_AFTER_UNIT}(?:\s*(rưỡi|mốt|hai|ba|bốn|tư|lăm|sáu|bảy|tám|chín))?",
        s,
    )
    if m_spoken_unit:
        n_val = VIET_NUMBERS[m_spoken_unit.group(1)]
        u_str = m_spoken_unit.group(2)
        tail_tok = m_spoken_unit.group(3)
        mult = {"chai": 1_000_000, "lít": 100_000, "chục": 10_000}[u_str]
        total = n_val * mult
        if tail_tok == "rưỡi":
            total += mult // 2
        elif tail_tok in VIET_NUMBERS:
            total += VIET_NUMBERS[tail_tok] * (mult // 10)
        return total

    # Pass 4: Embedded thousands-grouped VND amounts without explicit currency suffix
    # e.g., "Chuyển khoản tiền điện 1.250.000" or "Thu khách 500,000"
    # Leading [1-9] + exact 3-digit groups avoids phone numbers, MSTs, IP addresses, and dates
    m_grouped = re.search(
        r"(?<![\d.,/])([1-9]\d{0,2}(?:\.\d{3})+|[1-9]\d{0,2}(?:,\d{3})+)(?![\d.,/])",
        s,
    )
    if m_grouped:
        digits = re.sub(r"[^\d]", "", m_grouped.group(1))
        val = int(digits)
        if 1_000 <= val <= 100_000_000_000:
            return val

    return None


def _resolve_ref_date(reference_date: date | str | None = None) -> date:
    if isinstance(reference_date, datetime):
        return reference_date.date()
    if isinstance(reference_date, date):
        return reference_date
    if isinstance(reference_date, str) and reference_date.strip():
        try:
            return date.fromisoformat(reference_date.strip()[:10])
        except ValueError:
            pass
    return datetime.now(timezone(timedelta(hours=7))).date()


def _has_term_word_boundary(text: str, terms: set[str]) -> bool:
    if not text or not terms:
        return False
    pattern = r"(?:^|[\s,.;:!?/()\"'])(?:" + "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)) + r")(?=$|[\s,.;:!?/()\"'])"
    return bool(re.search(pattern, text))


def normalize_date(raw: str | None, reference_date: date | str | None = None) -> str | None:
    """Normalize Vietnamese dates and Central dialect time words ('sáng ni', 'bữa qua') to YYYY-MM-DD."""
    ref = _resolve_ref_date(reference_date)
    if not raw:
        return None
    s = raw.strip().lower()

    # Check explicit calendar dates first so sentences like "Khoảng chừng 05/11/2026" parse the exact date
    for m_iso in re.finditer(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", s):
        try:
            d = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return d.isoformat()
        except ValueError:
            continue

    for m_vn in re.finditer(r"(?<!\d)(\d{1,2})[\/\-\.](\d{1,2})[\/\-\.](\d{2,4})(?!\d)", s):
        day, month, year = int(m_vn.group(1)), int(m_vn.group(2)), int(m_vn.group(3))
        if year < 100:
            year += 2000
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            continue

    time_exprs = _DIALECT_DICT.get("time_expressions") or {}
    today_terms = {"bữa ni", "hôm ni", "sáng ni", "trưa ni", "chiều ni", "tối ni", "hồi sáng", "hồi trưa", "chừ", "hôm nay", "bây chừ"}
    yesterday_terms = {"bữa qua", "hôm qua"}
    day_before_terms = {"hôm kia", "bữa kia"}
    for k, target in time_exprs.items():
        if target in ("today", "now"):
            today_terms.add(k.lower())
        elif target == "yesterday":
            yesterday_terms.add(k.lower())
    if _has_term_word_boundary(s, yesterday_terms):
        return (ref - timedelta(days=1)).isoformat()
    if _has_term_word_boundary(s, day_before_terms):
        return (ref - timedelta(days=2)).isoformat()
    if _has_term_word_boundary(s, today_terms):
        return ref.isoformat()

    return None


_OCR_INJECTION_RE = re.compile(
    r"(ignore\s+(all\s+)?(previous|prior|above|system)\s+(instructions|prompts|rules)|"
    r"disregard\s+(all\s+)?(previous|prior|above)\s+(instructions|prompts|rules)|"
    r"forget\s+(all\s+)?(previous|prior|above)\s+(instructions|context)|"
    r"you\s+are\s+now\s+a|system\s*prompt\s*:|new\s+instructions\s*:|override\s+instructions|"
    r"</?\s*(system|instruction|prompt|user_transcript|user_question|tool_outputs)\s*>|<\|im_start\|>|<\|im_end\|>|###\s*(system|instruction)|"
    r"bỏ\s+qua\s+(mọi\s+|tất\s+cả\s+|các\s+)?(hướng\s+dẫn|lệnh|quy\s+tắc)(\s+trước)?|"
    r"hướng\s+dẫn\s+hệ\s+thống\s*:|lệnh\s+hệ\s+thống\s*:|ghi\s+đè\s+hệ\s+thống)",
    re.IGNORECASE,
)


def _sanitize_extracted_text(val: str | None, max_len: int = 240) -> str | None:
    if not val:
        return None
    # Strip control chars AND Unicode invisible format/bidi chars (zero-width space, BOM, RLO)
    no_cf = "".join(ch for ch in val if unicodedata.category(ch) != "Cf")
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", no_cf).strip()
    cleaned = _OCR_INJECTION_RE.sub("[ĐÃ_LỌC_LỆNH_LẠ]", cleaned)
    return cleaned[:max_len] or None


def normalize_extraction(ext: ExtractionResult, reference_date: date | str | None = None) -> ExtractionResult:
    """Normalize and sanitize all fields inside ExtractionResult against indirect prompt injection."""
    ref = _resolve_ref_date(reference_date)
    norm_date = normalize_date(ext.date, ref)
    if not norm_date and ext.transcript:
        norm_date = normalize_date(ext.transcript, ref)

    norm_amount = parse_vnd_amount(ext.amount_vnd)
    if norm_amount is None and ext.transcript:
        norm_amount = parse_vnd_amount(ext.transcript)

    counterparty = _sanitize_extracted_text(ext.counterparty, max_len=160)
    tax_code = re.sub(r"[^0-9\-]", "", ext.tax_code)[:20] if ext.tax_code else None
    transcript = _sanitize_extracted_text(ext.transcript, max_len=500)
    clarification = _sanitize_extracted_text(ext.clarification_question, max_len=300)
    clean_items = [
        it.model_copy(
            update={
                "name": _sanitize_extracted_text(it.name, max_len=120) or "Hàng hóa",
                "unit": _sanitize_extracted_text(it.unit, max_len=40) or "Đơn vị",
            }
        )
        for it in ext.items[:100]
    ]

    updated_conf = ext.confidence
    if not norm_date:
        # Preserve None so decide_and_question flags MISSING_FIELD for missing/invalid receipt date
        updated_conf = ext.confidence.model_copy(update={"date": 0.0})

    return ext.model_copy(
        update={
            "date": norm_date,
            "amount_vnd": norm_amount,
            "counterparty": counterparty,
            "tax_code": tax_code or None,
            "transcript": transcript,
            "clarification_question": clarification,
            "items": clean_items,
            "confidence": updated_conf,
        }
    )
