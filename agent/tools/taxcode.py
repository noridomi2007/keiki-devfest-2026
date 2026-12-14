from __future__ import annotations

import re
from agent.schemas import ExtractionResult, Repository, Warning

_VALID_VN_TAX_CODE_RE = re.compile(r"^(?:\d{10}|\d{10}-\d{3}|\d{13})$")


async def lookup_tax_code_warning(
    ext: ExtractionResult,
    repo: Repository,
) -> list[Warning]:
    """Validate Vietnamese tax code format (10 or 13 digits) and flag known suspended tax codes."""
    if not ext.tax_code:
        return []

    clean_code = ext.tax_code.strip()
    digits = re.sub(r"\D", "", clean_code)
    if len(digits) == 10:
        canonical = digits
    elif len(digits) == 13:
        canonical = f"{digits[:10]}-{digits[10:]}"
    else:
        canonical = clean_code

    if not _VALID_VN_TAX_CODE_RE.match(canonical):
        return [
            Warning(
                code="TAX_CODE_NOT_FOUND",
                severity="medium",
                message=f"Mã số thuế '{clean_code}' không đúng định dạng 10 hoặc 13 chữ số của Tổng cục Thuế.",
            )
        ]

    info = await repo.lookup_tax_code(canonical)
    if info is None and len(digits) == 13:
        # Also check the 10-digit parent company tax code for 13-digit branch MSTs
        info = await repo.lookup_tax_code(digits[:10])
    if info is not None and info.status != "dang_hoat_dong":
        return [
            Warning(
                code="TAX_CODE_NOT_FOUND",
                severity="medium",
                message=f"Mã số thuế '{clean_code}' ({info.name}) đang ở trạng thái ngừng hoạt động.",
            )
        ]
    return []
