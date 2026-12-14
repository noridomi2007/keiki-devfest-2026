from __future__ import annotations

from agent.normalize import normalize_text
from agent.schemas import ExtractionResult, Repository, Warning


async def check_duplicate(
    ext: ExtractionResult,
    repo: Repository,
    household_id: str,
    sha256: str | None = None,
    doc_kind: str = "image",
) -> tuple[list[Warning], str | None]:
    """Detect exact duplicates (DUPLICATE) and cross-modal duplicates between paper receipt and bank transfer (CROSS_DUPLICATE)."""
    if not sha256 and (not ext.date or not ext.amount_vnd):
        return [], None

    cp_norm = normalize_text(ext.counterparty)
    matches = await repo.find_duplicates(
        household_id=household_id,
        counterparty_norm=cp_norm or None,
        date=ext.date or "",
        amount_vnd=ext.amount_vnd or 0,
        sha256=sha256,
        doc_kind=doc_kind,
        tx_type=ext.type,
    )

    if not matches:
        return [], None

    orig = matches[0]
    amount_fmt = f"{(ext.amount_vnd or orig.amount_vnd):,}".replace(",", ".")

    # Check if this is an exact same binary file re-upload (always DUPLICATE, never CROSS_DUPLICATE)
    is_exact_file = False
    if sha256 and hasattr(repo, "documents"):
        orig_doc_ids = set(orig.linked_document_ids)
        if orig.document_id:
            orig_doc_ids.add(orig.document_id)
        for did in orig_doc_ids:
            d = repo.documents.get(did) if isinstance(getattr(repo, "documents", None), dict) else None
            if d is not None and getattr(d, "sha256", None) == sha256:
                is_exact_file = True
                break

    if is_exact_file:
        return [
            Warning(
                code="DUPLICATE",
                severity="high",
                message=(
                    f"Chứng từ {amount_fmt} đ ngày {ext.date or orig.date} tại '{orig.counterparty or 'đối tác này'}' "
                    f"đã được chụp/tải lên trước đó (Mã: {orig.id})."
                ),
            )
        ], orig.id

    # Cross-modal duplicate: transfer screenshot matching an existing paper receipt (or vice versa / voice + receipt)
    effective_transfer = doc_kind == "transfer" or (doc_kind == "image" and ext.payment_method == "transfer")
    is_cross_transfer_to_receipt = effective_transfer and (
        orig.payment_method != "transfer" or (orig.document_id is not None and len(orig.linked_document_ids) < 2 and doc_kind == "transfer")
    )
    is_cross_receipt_to_transfer = doc_kind == "image" and not effective_transfer and orig.payment_method == "transfer"
    is_cross_audio_to_doc = doc_kind == "audio" and orig.document_id is not None

    if is_cross_transfer_to_receipt:
        return [
            Warning(
                code="CROSS_DUPLICATE",
                severity="high",
                message=(
                    f"Phát hiện ảnh chuyển khoản {amount_fmt} đ trùng khớp với hóa đơn giấy "
                    f"'{orig.counterparty or 'cùng ngày'}' ({orig.date}). Có thể đây là thanh toán cho hóa đơn đó."
                ),
            )
        ], orig.id

    if is_cross_receipt_to_transfer:
        return [
            Warning(
                code="CROSS_DUPLICATE",
                severity="high",
                message=(
                    f"Hóa đơn giấy {amount_fmt} đ này trùng khớp với giao dịch chuyển khoản "
                    f"'{orig.counterparty or 'cùng ngày'}' ({orig.date}). Gợi ý gộp làm một giao dịch."
                ),
            )
        ], orig.id

    if is_cross_audio_to_doc:
        return [
            Warning(
                code="CROSS_DUPLICATE",
                severity="high",
                message=(
                    f"Lệnh giọng nói {amount_fmt} đ trùng khớp với chứng từ ảnh đã ghi sổ "
                    f"'{orig.counterparty or 'cùng ngày'}' ({orig.date}). Gợi ý gộp để tránh ghi trùng 2 lần."
                ),
            )
        ], orig.id

    return [
        Warning(
            code="DUPLICATE",
            severity="high",
            message=(
                f"Chứng từ {amount_fmt} đ ngày {ext.date or orig.date} tại '{orig.counterparty or 'đối tác này'}' "
                f"đã được ghi sổ trước đó (Mã: {orig.id})."
            ),
        )
    ], orig.id
