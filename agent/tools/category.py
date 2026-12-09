from __future__ import annotations

import re
from agent.normalize import normalize_text
from agent.schemas import CategoryType, ExtractionResult, TaxGroupType


def _has_word_phrase(text: str, phrases: list[str]) -> bool:
    if not text or not phrases:
        return False
    pattern = rf"(?:^|\s)(?:{'|'.join(re.escape(p) for p in phrases)})(?:\s|$)"
    return bool(re.search(pattern, text))


def classify_category_and_tax(ext: ExtractionResult) -> tuple[CategoryType | None, TaxGroupType]:
    """Assign category and Circular 152/2025/TT-BTC tax_group based on transaction type & items."""
    tx_type = ext.type or "expense"
    combined_text = normalize_text(
        " ".join(
            [
                ext.counterparty or "",
                ext.transcript or "",
                " ".join(i.name for i in ext.items),
            ]
        )
    )

    if tx_type == "expense":
        cat: CategoryType = ext.category or "nhap_hang"
        if ext.category not in ("nhap_hang", "chi_phi_van_hanh", "luong", "thue_phi", "chi_khac"):
            if _has_word_phrase(
                combined_text,
                [
                    "tien dien",
                    "dien luc",
                    "evn",
                    "hoa don dien",
                    "tien nuoc",
                    "cap nuoc",
                    "hoa don nuoc",
                    "internet",
                    "vien thong",
                    "wifi",
                    "mat bang",
                    "thue nha",
                    "gas",
                    "rac",
                    "ve sinh",
                ],
            ):
                cat = "chi_phi_van_hanh"
            elif _has_word_phrase(combined_text, ["luong", "phu cap", "nhan vien", "cong nhat"]):
                cat = "luong"
            elif _has_word_phrase(combined_text, ["thue", "le phi", "mon bai", "kho bac"]):
                cat = "thue_phi"
            else:
                cat = "nhap_hang"
        return cat, "khong_tinh_thue"

    # Revenue classification under Circular 152/2025/TT-BTC & Circular 40/2021/TT-BTC
    cat_rev: CategoryType = ext.category if ext.category in ("ban_hang", "dich_vu", "an_uong", "thu_khac") else "ban_hang"

    # Honor explicit user/form tax_group if provided for revenue
    if ext.tax_group and ext.tax_group != "khong_tinh_thue":
        if ext.tax_group == "cho_thue_tai_san":
            return "dich_vu", "cho_thue_tai_san"
        if ext.tax_group == "san_xuat_van_tai_an_uong":
            return "an_uong" if cat_rev == "an_uong" else cat_rev, "san_xuat_van_tai_an_uong"
        if ext.tax_group == "dich_vu_xay_dung":
            return "dich_vu" if cat_rev != "dich_vu" else cat_rev, "dich_vu_xay_dung"
        if ext.tax_group == "kinh_doanh_khac":
            return cat_rev, "kinh_doanh_khac"
        if ext.tax_group == "phan_phoi_hang_hoa":
            return cat_rev, "phan_phoi_hang_hoa"

    if _has_word_phrase(
        combined_text,
        ["cho thue mat bang", "cho thue nha", "cho thue tai san", "cho thue kho", "cho thue xe", "thue mat bang", "cho thue"],
    ):
        return "dich_vu", "cho_thue_tai_san"  # 10% (5% VAT + 5% PIT)

    if _has_word_phrase(
        combined_text,
        ["ban si", "xuat si", "dong goi", "ca phe hat", "gao", "tap hoa", "phan phoi"],
    ) and not _has_word_phrase(combined_text, ["ly ca phe", "quan an"]):
        return "ban_hang", "phan_phoi_hang_hoa"  # 1.5% (1% VAT + 0.5% PIT)

    if _has_word_phrase(
        combined_text,
        [
            "mi quang",
            "bun bo",
            "ca phe",
            "nuoc mia",
            "banh trang thit heo",
            "quan an",
            "com tam",
            "pho bo",
            "banh mi",
            "tra dao",
            "tra sua",
            "com",
            "banh trang",
            "an uong",
            "to mi",
            "to bun",
            "to pho",
            "ly ca phe",
            "ly tra",
        ],
    ) or bool(re.search(r"\b\d+\s+(?:to|ly)\b", combined_text)):
        cat_rev = "an_uong"
        return cat_rev, "san_xuat_van_tai_an_uong"  # 4.5% (3% VAT + 1.5% PIT)

    if _has_word_phrase(
        combined_text,
        ["dich vu", "luu tru", "homestay", "giat ui", "du lich", "thiet ke", "tu van", "xay dung", "sua chua", "bao tri", "in an"],
    ):
        cat_rev = "dich_vu"
        return cat_rev, "dich_vu_xay_dung"  # 7% (5% VAT + 2% PIT)

    tax_grp: TaxGroupType = "phan_phoi_hang_hoa"
    if cat_rev == "an_uong":
        tax_grp = "san_xuat_van_tai_an_uong"
    elif cat_rev == "dich_vu":
        tax_grp = "dich_vu_xay_dung"
    elif cat_rev == "ban_hang":
        tax_grp = "phan_phoi_hang_hoa"  # 1.5% (1% VAT + 0.5% PIT)
    else:
        tax_grp = "kinh_doanh_khac"  # 3%

    return cat_rev, tax_grp
