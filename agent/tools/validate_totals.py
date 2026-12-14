from __future__ import annotations

from agent.schemas import ExtractionResult, Warning


def validate_totals(
    ext: ExtractionResult,
    tolerance_pct: float = 0.01,
    tolerance_min_vnd: int = 1000,
) -> list[Warning]:
    """Check both per-line arithmetic (qty * unit_price == line_total) and sum(items) == amount_vnd."""
    if not ext.items:
        return []

    warnings: list[Warning] = []

    # 1. Per-line arithmetic check: catch OCR mistakes where qty * unit_price != line_total
    for item in ext.items:
        if item.quantity > 0 and item.unit_price_vnd > 0 and item.line_total_vnd > 0:
            expected_line = int(round(item.quantity * item.unit_price_vnd))
            line_diff = abs(expected_line - item.line_total_vnd)
            line_tol = max(tolerance_min_vnd, int(expected_line * tolerance_pct))
            if line_diff > line_tol:
                exp_fmt = f"{expected_line:,}".replace(",", ".")
                got_fmt = f"{item.line_total_vnd:,}".replace(",", ".")
                warnings.append(
                    Warning(
                        code="TOTAL_MISMATCH",
                        severity="high",
                        message=(
                            f"Dòng hàng '{item.name}' ({item.quantity:g} × {item.unit_price_vnd:,} đ = {exp_fmt} đ) "
                            f"lệch so với thành tiền {got_fmt} đ.".replace(",", ".")
                        ),
                    )
                )
                break

    # 2. Invoice grand-total reconciliation
    if ext.amount_vnd is None or ext.amount_vnd <= 0:
        return warnings

    items_sum = sum(item.line_total_vnd for item in ext.items)
    if items_sum <= 0:
        return warnings

    diff = abs(items_sum - ext.amount_vnd)
    allowed = max(tolerance_min_vnd, int(ext.amount_vnd * tolerance_pct))

    if diff > allowed:
        # Check whether the difference matches standard Vietnamese VAT (8% or 10%) added onto pre-tax line items
        vat_8_total = int(round(items_sum * 1.08))
        vat_10_total = int(round(items_sum * 1.10))
        if abs(vat_8_total - ext.amount_vnd) <= allowed or abs(vat_10_total - ext.amount_vnd) <= allowed:
            vat_rate = "8%" if abs(vat_8_total - ext.amount_vnd) <= allowed else "10%"
            warnings.append(
                Warning(
                    code="TOTAL_MISMATCH",
                    severity="info",
                    message=(
                        f"Tổng hàng hóa trước thuế ({items_sum:,} đ) cộng thuế GTGT {vat_rate} khớp với "
                        f"tổng thanh toán ({ext.amount_vnd:,} đ).".replace(",", ".")
                    ),
                )
            )
            return warnings

        warnings.append(
            Warning(
                code="TOTAL_MISMATCH",
                severity="high",
                message=(
                    f"Tổng các mặt hàng ({items_sum:,} đ) lệch {diff:,} đ so với tổng ghi trên chứng từ "
                    f"({ext.amount_vnd:,} đ).".replace(",", ".")
                ),
            )
        )
    return warnings
