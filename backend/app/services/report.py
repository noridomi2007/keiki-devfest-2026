from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re
import statistics
from agent.normalize import normalize_text
from agent.report import summarize_report
from backend.app.core.config import settings, vn_today_iso
from backend.app.models import (
    LoanReadinessSummary,
    PeriodLockState,
    PriceIncreaseAlert,
    ReportResponse,
    TaxBreakdownItem,
    TaxThresholdSummary,
    TopItemSummary,
)
from backend.app.repositories.memory import MemoryRepo


TAX_RATES: dict[str, tuple[str, float]] = {
    "phan_phoi_hang_hoa": ("Phân phối, cung cấp hàng hóa (GTGT 1% + TNCN 0,5%)", 1.5),
    "san_xuat_van_tai_an_uong": ("Sản xuất, vận tải, dịch vụ gắn với hàng hóa, ăn uống (GTGT 3% + TNCN 1,5%)", 4.5),
    "dich_vu_xay_dung": ("Dịch vụ, lưu trú, du lịch, xây dựng không bao thầu (GTGT 5% + TNCN 2%)", 7.0),
    "cho_thue_tai_san": ("Cho thuê tài sản, mặt bằng (GTGT 5% + TNCN 5%)", 10.0),
    "kinh_doanh_khac": ("Hoạt động kinh doanh khác (GTGT 2% + TNCN 1%)", 3.0),
}

VAT_ONLY_RATES: dict[str, float] = {
    "phan_phoi_hang_hoa": 1.0,
    "san_xuat_van_tai_an_uong": 3.0,
    "dich_vu_xay_dung": 5.0,
    "cho_thue_tai_san": 5.0,
    "kinh_doanh_khac": 2.0,
}


def _vnd_round_pct(amount: int, pct: float) -> int:
    """Compute exact integer VND tax amount using Decimal ROUND_HALF_UP (avoids IEEE-754 float drift)."""
    d_amt = Decimal(int(amount))
    d_rate = Decimal(str(pct)) / Decimal("100")
    return int((d_amt * d_rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _resolve_period_bounds(period: str, anchor: str | None) -> tuple[str, str, str, int]:
    """Return (date_from, date_to, month_prefix, ref_year) using valid calendar boundaries."""
    try:
        ref = date.fromisoformat((anchor or "")[:10])
    except ValueError:
        ref = date.fromisoformat(vn_today_iso())
    month_prefix = f"{ref.year:04d}-{ref.month:02d}"
    last_day = calendar.monthrange(ref.year, ref.month)[1]

    if period == "week":
        start = ref - timedelta(days=ref.weekday())
        end = start + timedelta(days=6)
        return start.isoformat(), end.isoformat(), month_prefix, ref.year
    if period == "quarter":
        q_start_month = ((ref.month - 1) // 3) * 3 + 1
        q_end_month = q_start_month + 2
        q_last_day = calendar.monthrange(ref.year, q_end_month)[1]
        return (
            f"{ref.year:04d}-{q_start_month:02d}-01",
            f"{ref.year:04d}-{q_end_month:02d}-{q_last_day:02d}",
            month_prefix,
            ref.year,
        )
    if period == "year":
        return f"{ref.year:04d}-01-01", f"{ref.year:04d}-12-31", month_prefix, ref.year

    return f"{month_prefix}-01", f"{month_prefix}-{last_day:02d}", month_prefix, ref.year


async def build_report(
    repo: MemoryRepo,
    household_id: str = "",
    period: str = "month",
    anchor: str | None = None,
    include_ai_summary: bool = True,
) -> ReportResponse:
    """Compute financial totals, Circular 152/2025/TT-BTC tax estimates, and Bank Loan Readiness."""
    date_from, date_to, month_prefix, ref_year = _resolve_period_bounds(period, anchor or vn_today_iso())

    all_tx = repo.list_transactions(household_id=household_id, date_from=date_from, date_to=date_to)
    recorded_tx = [t for t in all_tx if t.status == "recorded"]
    pending_tx = [t for t in repo.list_transactions(household_id=household_id, status="needs_review")]

    revenue_vnd = sum(t.amount_vnd for t in recorded_tx if t.type == "revenue")
    expense_vnd = sum(t.amount_vnd for t in recorded_tx if t.type == "expense")
    profit_vnd = revenue_vnd - expense_vnd

    hh = repo.get_household(household_id) or {}
    year_prefix = f"{ref_year:04d}"
    ytd_recorded = [
        t
        for t in repo.list_transactions(
            household_id=household_id,
            date_from=f"{year_prefix}-01-01",
            date_to=f"{year_prefix}-12-31",
        )
        if t.status == "recorded" and t.type == "revenue"
    ]
    ytd_revenue_vnd = sum(t.amount_vnd for t in ytd_recorded)
    active_months = max(1, len({t.date[:7] for t in ytd_recorded if len(t.date) >= 7}))
    if ytd_recorded:
        annualized_revenue_vnd = max(
            ytd_revenue_vnd,
            int((Decimal(ytd_revenue_vnd) * Decimal("12") / Decimal(active_months)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        )
    else:
        period_mult = {"week": 52, "quarter": 4, "year": 1}.get(period, 12)
        annualized_revenue_vnd = revenue_vnd * period_mult

    # Actual recorded/annualized revenue exceeding statutory thresholds MUST override lower self-declared profile tier,
    # while an explicitly declared higher tier (e.g., 500m_to_3b) is never downgraded early in the year.
    hh_tier = hh.get("revenue_tier") or ""
    effective_rev_for_tier = max(ytd_revenue_vnd, annualized_revenue_vnd)
    if hh_tier == "over_3b" or effective_rev_for_tier > 3_000_000_000:
        regime_code = "over_3b"
    elif ytd_revenue_vnd > 500_000_000 or annualized_revenue_vnd > 500_000_000:
        regime_code = "1b_to_3b" if effective_rev_for_tier >= 1_000_000_000 else "500m_to_1b"
    elif hh_tier == "500m_to_3b":
        regime_code = "500m_to_1b"
    elif hh_tier == "under_500m" or effective_rev_for_tier <= 500_000_000:
        regime_code = "under_500m"
    else:
        regime_code = "500m_to_1b"

    is_exempt = regime_code == "under_500m"
    use_net_income = (not is_exempt) and (hh.get("tax_method") == "net_income" or regime_code == "over_3b")

    # Tax breakdown under Circular 152/2025/TT-BTC
    group_rev: dict[str, int] = defaultdict(int)
    for t in recorded_tx:
        if t.type == "revenue":
            grp = t.tax_group if t.tax_group in TAX_RATES else "phan_phoi_hang_hoa"
            group_rev[grp] += t.amount_vnd

    tax_breakdown: list[TaxBreakdownItem] = []
    total_tax_vnd = 0
    if use_net_income:
        net_pit_pct = 17.0 if regime_code == "over_3b" else 15.0
        total_net_pit = _vnd_round_pct(max(0, profit_vnd), net_pit_pct)
        total_rev_for_alloc = sum(group_rev.values())
        allocated_pit = 0
        non_zero_groups = [k for k in TAX_RATES if group_rev.get(k, 0) > 0]
        last_nz = non_zero_groups[-1] if non_zero_groups else None

        for grp_key, (label, _rate_pct) in TAX_RATES.items():
            rev_val = group_rev.get(grp_key, 0)
            vat_pct = VAT_ONLY_RATES[grp_key]
            vat_val = _vnd_round_pct(rev_val, vat_pct)
            if rev_val > 0 and total_rev_for_alloc > 0:
                if grp_key == last_nz:
                    pit_share = max(0, total_net_pit - allocated_pit)
                else:
                    pit_share = int(
                        (Decimal(total_net_pit) * Decimal(rev_val) / Decimal(total_rev_for_alloc)).quantize(
                            Decimal("1"), rounding=ROUND_HALF_UP
                        )
                    )
                    allocated_pit += pit_share
            else:
                pit_share = 0
            tax_val = vat_val + pit_share
            eff_rate = round((tax_val / rev_val) * 100.0, 2) if rev_val > 0 else vat_pct
            total_tax_vnd += tax_val
            tax_breakdown.append(
                TaxBreakdownItem(
                    tax_group=grp_key,  # type: ignore[arg-type]
                    label=f"{label.split('(')[0].strip()} (GTGT {vat_pct:g}% + TNCN {int(net_pit_pct)}% lãi)",
                    revenue_vnd=rev_val,
                    rate_pct=eff_rate,
                    tax_vnd=tax_val,
                )
            )
    else:
        for grp_key, (label, rate_pct) in TAX_RATES.items():
            rev_val = group_rev.get(grp_key, 0)
            eff_rate = 0.0 if is_exempt else rate_pct
            tax_val = 0 if is_exempt else _vnd_round_pct(rev_val, rate_pct)
            total_tax_vnd += tax_val
            tax_breakdown.append(
                TaxBreakdownItem(
                    tax_group=grp_key,  # type: ignore[arg-type]
                    label=label,
                    revenue_vnd=rev_val,
                    rate_pct=eff_rate,
                    tax_vnd=tax_val,
                )
            )

    # Top items by spend/revenue
    item_totals: dict[str, int] = defaultdict(int)
    for t in recorded_tx:
        if t.items:
            for item in t.items:
                item_totals[item.name] += item.line_total_vnd
        elif t.counterparty:
            item_totals[t.counterparty] += t.amount_vnd

    top_items = [
        TopItemSummary(name=name, total_vnd=val)
        for name, val in sorted(item_totals.items(), key=lambda x: x[1], reverse=True)[:5]
    ]

    # Price increases detected across transactions (including needs_review)
    price_increases: list[PriceIncreaseAlert] = []
    for t in all_tx:
        anomaly_warnings = [w for w in t.warnings if w.code == "PRICE_ANOMALY"]
        if anomaly_warnings and t.items:
            cp_norm = normalize_text(t.counterparty) or None
            matched_any = False
            for item in t.items:
                item_norm = normalize_text(item.name)
                pts = await repo.price_history(
                    household_id=household_id,
                    item_norm=item_norm,
                    counterparty_norm=cp_norm,
                    limit=10,
                )
                hist_vals = [p.unit_price_vnd for p in pts if p.unit_price_vnd > 0 and p.date != t.date]
                if not hist_vals:
                    hist_vals = [p.unit_price_vnd for p in pts if p.unit_price_vnd > 0]
                med_vnd = int(round(statistics.median(hist_vals))) if hist_vals else 0
                if med_vnd > 0 and ((item.unit_price_vnd - med_vnd) / med_vnd) > 0.30:
                    matched_any = True
                    price_increases.append(
                        PriceIncreaseAlert(
                            item=item.name,
                            counterparty=t.counterparty or "Nhà cung cấp",
                            old_vnd=med_vnd,
                            new_vnd=item.unit_price_vnd,
                            pct=round(((item.unit_price_vnd - med_vnd) / med_vnd) * 100, 1),
                        )
                    )
            if not matched_any:
                first_item = t.items[0]
                # price.py formats "(new_price đ) cao hơn X% ... (median_price đ)" -> take the LAST parenthetical as old_vnd
                ref_matches = re.findall(r"\(([\d\.]+)\s*đ\)", anomaly_warnings[0].message)
                parsed_ref = int(ref_matches[-1].replace(".", "")) if ref_matches else 0
                if parsed_ref > 0 and first_item.unit_price_vnd > parsed_ref:
                    price_increases.append(
                        PriceIncreaseAlert(
                            item=first_item.name,
                            counterparty=t.counterparty or "Nhà cung cấp",
                            old_vnd=parsed_ref,
                            new_vnd=first_item.unit_price_vnd,
                            pct=round(((first_item.unit_price_vnd - parsed_ref) / parsed_ref) * 100, 1),
                        )
                    )

    # Bank Loan Readiness score
    total_rec = len(recorded_tx)
    with_evidence = sum(
        1 for t in recorded_tx if t.document_id or len(t.linked_document_ids) > 0 or t.transcript
    )
    cross_verified = sum(1 for t in recorded_tx if len(t.linked_document_ids) >= 2)
    verified_ratio = round((with_evidence / total_rec) * 100.0, 1) if total_rec > 0 else 0.0

    loan_readiness = LoanReadinessSummary(
        verified_ratio_pct=verified_ratio,
        with_evidence_count=with_evidence,
        total_recorded_count=total_rec,
        cross_verified_count=cross_verified,
    )

    totals = {
        "revenue_vnd": revenue_vnd,
        "expense_vnd": expense_vnd,
        "profit_vnd": profit_vnd,
        "estimated_tax_vnd": total_tax_vnd,
    }

    if regime_code == "under_500m":
        recommended_books = [
            "S1a-HKD (Sổ doanh thu bán hàng hóa, dịch vụ)"
        ]
        status_label = "Dưới ngưỡng 500 triệu/năm — Thuộc diện miễn thuế GTGT & TNCN"
    elif regime_code == "500m_to_1b":
        recommended_books = [
            "S2a-HKD (Sổ doanh thu theo tỷ lệ % thuế)",
            "S2e-HKD (Sổ chi tiết tiền mặt & ngân hàng)",
        ]
        status_label = "Từ 500 triệu – dưới 1 tỷ/năm — Chịu thuế GTGT & TNCN theo tỷ lệ % hoặc thu nhập"
    elif regime_code == "1b_to_3b":
        recommended_books = [
            "S2a-HKD / S2b-HKD (Sổ doanh thu)",
            "S2c-HKD (Sổ chi tiết doanh thu, chi phí)",
            "S2d-HKD (Sổ chi tiết vật liệu, hàng hóa)",
            "S2e-HKD (Sổ chi tiết tiền)",
        ]
        status_label = "Từ 1 tỷ – 3 tỷ/năm — Lưu ý bắt buộc Hóa đơn điện tử khởi tạo từ máy tính tiền"
    else:
        recommended_books = [
            "S2b-HKD (Sổ doanh thu)",
            "S2c-HKD (Sổ chi tiết doanh thu, chi phí)",
            "S2d-HKD (Sổ chi tiết vật liệu, hàng hóa)",
            "S2e-HKD (Sổ chi tiết tiền)",
            "S3a-HKD (Sổ theo dõi nghĩa vụ thuế khác)",
        ]
        status_label = "Trên 3 tỷ/năm — Bắt buộc kê khai thuế TNCN theo thu nhập tính thuế (Doanh thu − Chi phí)"

    if use_net_income or hh.get("tax_method") == "net_income":
        for req_book in [
            "S2b-HKD (Sổ doanh thu)",
            "S2c-HKD (Sổ chi tiết doanh thu, chi phí)",
            "S2d-HKD (Sổ chi tiết vật liệu, hàng hóa)",
            "S2e-HKD (Sổ chi tiết tiền)",
        ]:
            if not any(req_book[:7] in b for b in recommended_books):
                recommended_books.append(req_book)

    method_note = "lợi nhuận ròng (Doanh thu − Chi phí)" if use_net_income else "tỷ lệ % trên doanh thu"
    tax_threshold = TaxThresholdSummary(
        annualized_revenue_vnd=annualized_revenue_vnd,
        recorded_revenue_vnd=ytd_revenue_vnd,
        regime_code=regime_code,  # type: ignore[arg-type]
        recommended_books=recommended_books,
        status_label=status_label,
        filing_deadline_note=(
            "Kê khai theo Quý: chậm nhất ngày cuối cùng của tháng đầu quý tiếp theo "
            "(30/04, 31/07, 31/10, 31/01). Kê khai theo Tháng: chậm nhất ngày 20 của tháng tiếp theo."
        ),
        disclaimer=(
            f"Số liệu thuế GTGT & TNCN trên đây là mức ước tính tạm tính theo {method_note} "
            "nhằm giúp hộ kinh doanh chủ động dòng tiền, không thay thế Tờ khai thuế chính thức (Mẫu 01/CNKD)."
        ),
    )

    lock_info = repo.get_period_lock(household_id, month_prefix)
    period_lock = PeriodLockState(
        month=month_prefix,
        locked=bool(lock_info),
        locked_at=lock_info.get("locked_at") if lock_info else None,
        locked_by=lock_info.get("locked_by") if lock_info else None,
    )

    summary_text: str | None = None
    if include_ai_summary:
        summary_text = await summarize_report(
            numbers={
                "period": {"from": date_from, "to": date_to},
                "totals": totals,
                "loan_readiness": loan_readiness.model_dump(),
                "pending_review": len(pending_tx),
                "price_increases": [p.model_dump() for p in price_increases[:5]],
            },
            gemini_api_key=settings.gemini_api_key or None,
            model=settings.gemini_model,
        )

    return ReportResponse(
        period={"from": date_from, "to": date_to},
        totals=totals,
        tax_breakdown=tax_breakdown,
        top_items=top_items,
        price_increases=price_increases,
        loan_readiness=loan_readiness,
        pending_review=len(pending_tx),
        summary_text=summary_text,
        tax_threshold=tax_threshold,
        period_lock=period_lock,
        eval_benchmark=None,
    )
