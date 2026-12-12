from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import logging
from pathlib import Path

from agent.client import (
    DEFAULT_GEMINI_MODEL,
    generate_content_with_failover,
    resolve_gemini_api_keys,
    resolve_gemini_model,
)

logger = logging.getLogger(__name__)
PROMPTS_DIR = Path(__file__).parent / "prompts"
_SUMMARY_CACHE: OrderedDict[str, str] = OrderedDict()
_MAX_SUMMARY_CACHE = 256


async def summarize_report(
    numbers: dict,
    gemini_api_key: str | None = None,
    model: str = DEFAULT_GEMINI_MODEL,
) -> str:
    """Generate a friendly 2-3 sentence Vietnamese business & loan-readiness insight using Google Gemini with bounded caching."""
    has_keys = bool(resolve_gemini_api_keys(gemini_api_key))
    model_name = resolve_gemini_model(model)
    serialized_numbers = json.dumps(numbers, ensure_ascii=False, sort_keys=True)
    if has_keys:
        cache_key = hashlib.sha256(f"{model_name}:{serialized_numbers}".encode("utf-8")).hexdigest()
        cached = _SUMMARY_CACHE.get(cache_key)
        if cached:
            _SUMMARY_CACHE.move_to_end(cache_key)
            return cached

        prompt_path = PROMPTS_DIR / "report_summary.vi.md"
        prompt_text = (
            prompt_path.read_text(encoding="utf-8")
            if prompt_path.exists()
            else "Hãy tóm tắt báo cáo thu chi hộ kinh doanh bằng 2-3 câu tiếng Việt dễ hiểu."
        )
        try:
            from google.genai import types

            resp, _model_used, _key_slot = await generate_content_with_failover(
                contents=[f"Dữ liệu thống kê kỳ kế toán (JSON):\n<report_data>{serialized_numbers}</report_data>"],
                config=types.GenerateContentConfig(
                    system_instruction=prompt_text,
                    temperature=0.2,
                ),
                explicit_key=gemini_api_key,
                explicit_model=model,
                operation="report",
            )
            if resp.text and resp.text.strip():
                summary = resp.text.strip()
                _SUMMARY_CACHE[cache_key] = summary
                if len(_SUMMARY_CACHE) > _MAX_SUMMARY_CACHE:
                    _SUMMARY_CACHE.popitem(last=False)
                return summary
        except Exception as exc:
            logger.warning("Gemini report summary failed, using deterministic fallback: %s", exc)

    totals = numbers.get("totals") or {}
    rev_num = int(totals.get("revenue_vnd") or 0)
    exp_num = int(totals.get("expense_vnd") or 0)
    prof_num = int(totals.get("profit_vnd") or 0)
    tax_num = int(totals.get("estimated_tax_vnd") or 0)

    rev = f"{rev_num:,}".replace(",", ".")
    exp = f"{exp_num:,}".replace(",", ".")
    prof_abs = f"{abs(prof_num):,}".replace(",", ".")
    tax = f"{tax_num:,}".replace(",", ".")

    loan = numbers.get("loan_readiness") or {}
    total_rec = int(loan.get("total_recorded_count") or 0)
    ratio = float(loan.get("verified_ratio_pct") or 0.0)
    cross_cnt = int(loan.get("cross_verified_count") or 0)
    pending_cnt = int(numbers.get("pending_review") or 0)

    if total_rec == 0:
        pending_note = f" (hiện có {pending_cnt} mục đang chờ duyệt trong mục Cần hỏi lại)" if pending_cnt > 0 else ""
        return (
            f"Trong kỳ này chưa có bút toán nào được ghi sổ chính thức{pending_note}. "
            "Anh/chị có thể chụp ảnh hóa đơn, nói lệnh giọng nói hoặc nhập tay để Keiki tự động tổng hợp sổ sách và ước tính thuế Thông tư 152/2025/TT-BTC."
        )

    profit_phrase = (
        f"lãi tạm tính {prof_abs} đ"
        if prof_num >= 0
        else f"lỗ tạm tính {prof_abs} đ (chi phí đang vượt doanh thu)"
    )

    if ratio >= 80.0:
        evidence_phrase = (
            f"Sổ sách đạt độ minh bạch cao với {ratio:g}% giao dịch có chứng từ gốc đối chiếu "
            f"({cross_cnt} giao dịch khớp cả hóa đơn giấy lẫn chuyển khoản), rất thuận lợi để nộp hồ sơ vay vốn ngân hàng."
        )
    elif ratio >= 50.0:
        evidence_phrase = (
            f"Tỷ lệ chứng từ gốc đối chiếu hiện đạt {ratio:g}% ({cross_cnt} giao dịch đối chiếu kép). "
            "Anh/chị nên chụp bổ sung hóa đơn/ảnh chuyển khoản cho các khoản nhập tay để tăng điểm tín dụng khi vay vốn."
        )
    else:
        evidence_phrase = (
            f"Tỷ lệ giao dịch có chứng từ gốc mới đạt {ratio:g}% ({cross_cnt} giao dịch đối chiếu kép), còn khá thấp. "
            "Anh/chị nên lưu kèm ảnh hóa đơn hoặc ảnh VietQR để đảm bảo minh bạch khi quyết toán thuế và làm hồ sơ ngân hàng."
        )

    return (
        f"Trong kỳ, tổng doanh thu đạt {rev} đ, chi phí {exp} đ, {profit_phrase} "
        f"(thuế hộ kinh doanh ước tính theo Thông tư 152/2025/TT-BTC là {tax} đ). "
        f"{evidence_phrase}"
    )
