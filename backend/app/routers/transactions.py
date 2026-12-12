from __future__ import annotations

from typing import Any
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Query, Response

from agent.schemas import AuditLogEntry, ExtractionResult, Transaction
from agent.tools.category import classify_category_and_tax
from agent.tools.validate_totals import validate_totals
from backend.app.core.errors import ApiError
from backend.app.models import (
    ConfirmRequest,
    RejectRequest,
    TransactionCreateRequest,
    TransactionListResponse,
    TransactionPatchRequest,
)
from backend.app.repositories import repo
from backend.app.core.security import require_session, sanitize_prompt_input, validate_safe_id
from backend.app.services.realtime import realtime_hub

_UNRESOLVED_ORIGINAL_WARNINGS = {"PRICE_ANOMALY", "TOTAL_MISMATCH", "TAX_CODE_NOT_FOUND"}

router = APIRouter(
    prefix="/api/transactions",
    tags=["transactions"],
    dependencies=[Depends(require_session)],
)


def _get_owned_transaction(tx_id: str, household_id: str) -> Transaction:
    clean_id = validate_safe_id(tx_id, "tx_id")
    tx = repo.get_transaction(clean_id)
    if not tx or tx.household_id != household_id:
        raise ApiError(status_code=404, code="NOT_FOUND", message="Không tìm thấy giao dịch.")
    return tx


def _ensure_period_unlocked(household_id: str, date_str: str) -> None:
    if repo.is_period_locked(household_id, date_str):
        month_label = date_str[:7] if len(date_str) >= 7 else date_str
        raise ApiError(
            status_code=409,
            code="PERIOD_LOCKED",
            message=f"Kỳ sổ tháng {month_label} đã được chốt khóa. Vui lòng mở khóa kỳ sổ tại trang Báo cáo nếu cần điều chỉnh.",
        )


def _append_audit(
    tx: Transaction,
    action: str,
    actor: str,
    summary: str,
    timestamp: str,
) -> list[AuditLogEntry]:
    entries = list(tx.audit_log)
    entries.append(
        AuditLogEntry(
            timestamp=timestamp,
            action=action,  # type: ignore[arg-type]
            actor=actor or "Chủ hộ",
            summary=summary,
        )
    )
    return entries


@router.get("", response_model=TransactionListResponse)
async def list_transactions(
    status: str | None = Query(None),
    type: str | None = Query(None),
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    session: dict[str, Any] = Depends(require_session),
) -> TransactionListResponse:
    hid = str(session.get("hid", ""))
    items = repo.list_transactions(
        household_id=hid,
        status=status,
        tx_type=type,
        date_from=from_date,
        date_to=to_date,
    )
    return TransactionListResponse(items=items, total=len(items))


@router.post("", response_model=Transaction, status_code=201)
async def create_manual_transaction(
    payload: TransactionCreateRequest,
    session: dict[str, Any] = Depends(require_session),
) -> Transaction:
    hid = str(session.get("hid", ""))
    actor = str(session.get("owner") or "Chủ hộ")
    _ensure_period_unlocked(hid, payload.date)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    clean_counterparty = sanitize_prompt_input(payload.counterparty, max_len=240) or None
    clean_tax_code = sanitize_prompt_input(payload.tax_code, max_len=25) or None
    clean_items = [
        it.model_copy(
            update={
                "name": sanitize_prompt_input(it.name, max_len=240) or "Hàng hóa",
                "unit": sanitize_prompt_input(it.unit, max_len=40) or "Đơn vị",
            }
        )
        for it in payload.items
    ]
    ext_tmp = ExtractionResult(
        date=payload.date,
        type=payload.type,
        category=payload.category,
        tax_group=payload.tax_group,
        amount_vnd=payload.amount_vnd,
        counterparty=clean_counterparty,
        items=clean_items,
    )
    cat, tax_grp = classify_category_and_tax(ext_tmp, honor_explicit_tax_group=bool(payload.tax_group))
    effective_tax_group = "khong_tinh_thue" if payload.type == "expense" else (payload.tax_group or tax_grp)
    amt_str = f"{payload.amount_vnd:,}".replace(",", ".") + " đ"
    tx = Transaction(
        id=f"txn_{uuid.uuid4().hex[:16]}",
        household_id=hid,
        document_id=None,
        linked_document_ids=[],
        duplicate_of_id=None,
        date=payload.date,
        type=payload.type,
        category=payload.category or cat,
        tax_group=effective_tax_group,
        payment_method=payload.payment_method,
        amount_vnd=payload.amount_vnd,
        counterparty=clean_counterparty,
        tax_code=clean_tax_code,
        items=clean_items,
        transcript=None,
        confidence={},
        status="recorded",
        clarification_question=None,
        warnings=[],
        audit_log=[
            AuditLogEntry(
                timestamp=now_iso,
                action="created",
                actor=actor,
                summary=f"Ghi tay bút toán {'thu' if payload.type == 'revenue' else 'chi'} {amt_str}",
            )
        ],
        source="manual",
        created_at=now_iso,
        updated_at=now_iso,
    )
    saved = repo.save_transaction(tx)
    realtime_hub.publish(
        hid,
        "transaction_created",
        {
            "source": "web",
            "transaction_id": saved.id,
            "counterparty": saved.counterparty or "Giao dịch mới",
            "amount_vnd": saved.amount_vnd,
            "tx_type": saved.type,
            "status": saved.status,
        },
    )
    return saved


@router.patch("/{tx_id}", response_model=Transaction)
async def patch_transaction(
    tx_id: str,
    payload: TransactionPatchRequest,
    session: dict[str, Any] = Depends(require_session),
) -> Transaction:
    hid = str(session.get("hid", ""))
    actor = str(session.get("owner") or "Chủ hộ")
    tx = _get_owned_transaction(tx_id, hid)
    _ensure_period_unlocked(hid, tx.date)

    updates = payload.model_dump(exclude_unset=True)
    if "date" in updates and updates["date"]:
        _ensure_period_unlocked(hid, str(updates["date"]))
    if "counterparty" in updates:
        updates["counterparty"] = sanitize_prompt_input(updates["counterparty"], max_len=240) or None
    if "tax_code" in updates:
        updates["tax_code"] = sanitize_prompt_input(updates["tax_code"], max_len=25) or None
    if "items" in updates and updates["items"] is not None:
        updates["items"] = [
            it.model_copy(
                update={
                    "name": sanitize_prompt_input(it.name, max_len=240) or "Hàng hóa",
                    "unit": sanitize_prompt_input(it.unit, max_len=40) or "Đơn vị",
                }
            )
            for it in (payload.items or [])
        ]

    # Guard status transitions via PATCH: rejected records must go through /restore, and unverified 1000đ placeholders cannot bypass confirm guard
    if "status" in updates and updates["status"] is not None:
        if tx.status == "rejected" and updates["status"] != "rejected":
            raise ApiError(
                status_code=400,
                code="USE_RESTORE_ENDPOINT",
                message="Bút toán đang nằm trong Thùng rác. Vui lòng dùng nút Khôi phục thay vì sửa trạng thái trực tiếp.",
            )
        if updates["status"] == "recorded" and "amount_vnd" not in updates:
            if tx.amount_vnd == 1000 and any(
                w.code == "MISSING_FIELD" and "số tiền" in w.message for w in tx.warnings
            ):
                raise ApiError(
                    status_code=400,
                    code="AMOUNT_REQUIRED_BEFORE_CONFIRM",
                    message="Chứng từ này chưa rõ số tiền thực tế. Vui lòng cập nhật số tiền trước khi ghi sổ.",
                )

    # Keep tax_group consistent when transaction type changes between revenue and expense
    next_type = updates.get("type", tx.type)
    next_tax_group = updates.get("tax_group", tx.tax_group)
    if next_type == "expense" and next_tax_group != "khong_tinh_thue":
        updates["tax_group"] = "khong_tinh_thue"
    elif next_type == "revenue" and (not next_tax_group or next_tax_group == "khong_tinh_thue"):
        ext_check = ExtractionResult(
            type="revenue",
            category=updates.get("category", tx.category),
            counterparty=updates.get("counterparty", tx.counterparty),
            transcript=tx.transcript,
            items=updates.get("items", tx.items) or [],
        )
        _, inferred_grp = classify_category_and_tax(ext_check)
        updates["tax_group"] = inferred_grp if inferred_grp != "khong_tinh_thue" else "phan_phoi_hang_hoa"

    # Once user explicitly edits amount_vnd, clear any MISSING_FIELD warning on 'số tiền'
    if "amount_vnd" in updates and updates["amount_vnd"] and updates["amount_vnd"] > 0:
        cleaned_warnings = []
        for w in tx.warnings:
            if w.code == "MISSING_FIELD" and "số tiền" in w.message:
                continue
            cleaned_warnings.append(w)
        if len(cleaned_warnings) != len(tx.warnings):
            updates["warnings"] = cleaned_warnings

    changes: list[str] = []
    if "amount_vnd" in updates and updates["amount_vnd"] != tx.amount_vnd:
        old_a = f"{tx.amount_vnd:,}".replace(",", ".")
        new_a = f"{int(updates['amount_vnd']):,}".replace(",", ".")
        changes.append(f"Số tiền: {old_a} đ → {new_a} đ")
    if "counterparty" in updates and updates["counterparty"] != tx.counterparty:
        changes.append(f"Đối tác: {tx.counterparty or 'Trống'} → {updates['counterparty'] or 'Trống'}")
    if "date" in updates and updates["date"] != tx.date:
        changes.append(f"Ngày: {tx.date} → {updates['date']}")
    if "type" in updates and updates["type"] != tx.type:
        changes.append(f"Loại: {tx.type} → {updates['type']}")
    if "category" in updates and updates["category"] != tx.category:
        changes.append(f"Danh mục: {tx.category or 'Trống'} → {updates['category'] or 'Trống'}")
    if "tax_group" in updates and updates["tax_group"] != tx.tax_group:
        changes.append(f"Nhóm thuế: {tx.tax_group} → {updates['tax_group']}")
    if "tax_code" in updates and updates["tax_code"] != tx.tax_code:
        changes.append(f"Mã số thuế: {tx.tax_code or 'Trống'} → {updates['tax_code'] or 'Trống'}")
    if "items" in updates and updates["items"] is not None and updates["items"] != tx.items:
        changes.append(f"Danh sách hàng hóa: {len(tx.items)} mục → {len(updates['items'])} mục")
    if "payment_method" in updates and updates["payment_method"] != tx.payment_method:
        changes.append(f"Thanh toán: {tx.payment_method} → {updates['payment_method']}")
    if "status" in updates and updates["status"] and updates["status"] != tx.status:
        changes.append(f"Trạng thái: {tx.status} → {updates['status']}")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    updates["updated_at"] = now_iso
    if "amount_vnd" in updates or "items" in updates:
        final_amount = int(updates.get("amount_vnd") or tx.amount_vnd)
        final_items = updates["items"] if "items" in updates and updates["items"] is not None else tx.items
        rechecked = validate_totals(ExtractionResult(amount_vnd=final_amount, items=final_items))
        base_warnings = updates.get("warnings", tx.warnings)
        kept_warnings = [w for w in base_warnings if w.code != "TOTAL_MISMATCH"]
        if rechecked:
            kept_warnings.extend(rechecked)
        updates["warnings"] = kept_warnings
        if not kept_warnings and "clarification_question" not in updates:
            updates["clarification_question"] = None
    if changes:
        updates["audit_log"] = _append_audit(tx, "edited", actor, "Cập nhật: " + "; ".join(changes), now_iso)
    updated_tx = tx.model_copy(update=updates)
    saved = repo.save_transaction(updated_tx)
    realtime_hub.publish(
        hid,
        "transaction_updated",
        {
            "source": "web",
            "action": "edited",
            "transaction_id": saved.id,
            "counterparty": saved.counterparty or "Giao dịch",
            "amount_vnd": saved.amount_vnd,
            "status": saved.status,
        },
    )
    return saved


@router.delete("/{tx_id}", status_code=204)
async def delete_transaction(
    tx_id: str,
    session: dict[str, Any] = Depends(require_session),
) -> Response:
    hid = str(session.get("hid", ""))
    actor = str(session.get("owner") or "Chủ hộ")
    tx = _get_owned_transaction(tx_id, hid)
    _ensure_period_unlocked(hid, tx.date)

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    soft_deleted = tx.model_copy(
        update={
            "status": "rejected",
            "audit_log": _append_audit(
                tx,
                "rejected",
                actor,
                "Xóa mềm (ẩn khỏi sổ chính, giữ nguyên nhật ký kiểm toán)",
                now_iso,
            ),
            "updated_at": now_iso,
        }
    )
    repo.save_transaction(soft_deleted)
    realtime_hub.publish(
        hid,
        "transaction_updated",
        {
            "source": "web",
            "action": "deleted",
            "transaction_id": soft_deleted.id,
            "counterparty": soft_deleted.counterparty or "Giao dịch",
            "amount_vnd": soft_deleted.amount_vnd,
            "status": soft_deleted.status,
        },
    )
    return Response(status_code=204)


@router.post("/{tx_id}/confirm", response_model=Transaction)
async def confirm_transaction(
    tx_id: str,
    payload: ConfirmRequest | None = None,
    session: dict[str, Any] = Depends(require_session),
) -> Transaction:
    hid = str(session.get("hid", ""))
    actor = str(session.get("owner") or "Chủ hộ")
    tx = _get_owned_transaction(tx_id, hid)
    _ensure_period_unlocked(hid, tx.date)

    if tx.status == "rejected":
        raise ApiError(
            status_code=400,
            code="TRANSACTION_REJECTED",
            message="Bút toán này đã bị hủy/xóa mềm. Vui lòng khôi phục từ Thùng rác trước khi duyệt.",
        )

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    merge_flag = payload.merge_into_duplicate if payload else False

    if not merge_flag and tx.amount_vnd == 1000 and any(
        w.code == "MISSING_FIELD" and "số tiền" in w.message for w in tx.warnings
    ):
        raise ApiError(
            status_code=400,
            code="AMOUNT_REQUIRED_BEFORE_CONFIRM",
            message="Chứng từ này chưa rõ số tiền thực tế. Vui lòng bấm 'Sửa lại số tiền' trước khi duyệt ghi vào sổ.",
        )

    if merge_flag and tx.duplicate_of_id:
        orig_tx = repo.get_transaction(tx.duplicate_of_id)
        if orig_tx and orig_tx.household_id == hid and orig_tx.status != "rejected":
            _ensure_period_unlocked(hid, orig_tx.date)
            merged_docs = list(orig_tx.linked_document_ids)
            for doc_id in ([tx.document_id] if tx.document_id else []) + tx.linked_document_ids:
                if doc_id and doc_id not in merged_docs:
                    merged_docs.append(doc_id)

            new_payment = "transfer" if tx.payment_method == "transfer" else orig_tx.payment_method
            orig_has_unresolved = orig_tx.status == "needs_review" and any(
                w.code in _UNRESOLVED_ORIGINAL_WARNINGS for w in orig_tx.warnings
            )
            updated_orig = orig_tx.model_copy(
                update={
                    "linked_document_ids": merged_docs,
                    "payment_method": new_payment,
                    "status": "needs_review" if orig_has_unresolved else "recorded",
                    "clarification_question": orig_tx.clarification_question if orig_has_unresolved else None,
                    "audit_log": _append_audit(
                        orig_tx,
                        "merged",
                        actor,
                        f"Gộp chứng từ trùng chéo {tx.id} ({', '.join(merged_docs)})",
                        now_iso,
                    ),
                    "updated_at": now_iso,
                }
            )
            repo.save_transaction(updated_orig)

            rejected_dup = tx.model_copy(
                update={
                    "status": "rejected",
                    "clarification_question": None,
                    "audit_log": _append_audit(
                        tx,
                        "merged",
                        actor,
                        f"Đã gộp chứng từ vào bút toán gốc {orig_tx.id}",
                        now_iso,
                    ),
                    "updated_at": now_iso,
                }
            )
            repo.save_transaction(rejected_dup)
            realtime_hub.publish(
                hid,
                "transaction_updated",
                {
                    "source": "web",
                    "action": "merged",
                    "transaction_id": updated_orig.id,
                    "counterparty": updated_orig.counterparty or "Giao dịch",
                    "amount_vnd": updated_orig.amount_vnd,
                    "status": updated_orig.status,
                },
            )
            return updated_orig

    confirmed_tx = tx.model_copy(
        update={
            "status": "recorded",
            "clarification_question": None,
            "audit_log": _append_audit(
                tx,
                "confirmed",
                actor,
                "Xác nhận duyệt ghi vào sổ chính",
                now_iso,
            ),
            "updated_at": now_iso,
        }
    )
    saved = repo.save_transaction(confirmed_tx)
    realtime_hub.publish(
        hid,
        "transaction_updated",
        {
            "source": "web",
            "action": "confirmed",
            "transaction_id": saved.id,
            "counterparty": saved.counterparty or "Giao dịch",
            "amount_vnd": saved.amount_vnd,
            "status": saved.status,
        },
    )
    return saved


@router.post("/{tx_id}/reject", response_model=Transaction)
async def reject_transaction(
    tx_id: str,
    payload: RejectRequest | None = None,
    session: dict[str, Any] = Depends(require_session),
) -> Transaction:
    hid = str(session.get("hid", ""))
    actor = str(session.get("owner") or "Chủ hộ")
    tx = _get_owned_transaction(tx_id, hid)
    _ensure_period_unlocked(hid, tx.date)

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    reason_note = f" ({payload.reason})" if payload and payload.reason else ""
    rejected_tx = tx.model_copy(
        update={
            "status": "rejected",
            "audit_log": _append_audit(
                tx,
                "rejected",
                actor,
                f"Từ chối / Không ghi vào sổ{reason_note}",
                now_iso,
            ),
            "updated_at": now_iso,
        }
    )
    saved = repo.save_transaction(rejected_tx)
    realtime_hub.publish(
        hid,
        "transaction_updated",
        {
            "source": "web",
            "action": "rejected",
            "transaction_id": saved.id,
            "counterparty": saved.counterparty or "Giao dịch",
            "amount_vnd": saved.amount_vnd,
            "status": saved.status,
        },
    )
    return saved


@router.post("/{tx_id}/restore", response_model=Transaction)
async def restore_transaction(
    tx_id: str,
    session: dict[str, Any] = Depends(require_session),
) -> Transaction:
    hid = str(session.get("hid", ""))
    actor = str(session.get("owner") or "Chủ hộ")
    tx = _get_owned_transaction(tx_id, hid)
    _ensure_period_unlocked(hid, tx.date)

    if tx.status != "rejected":
        raise ApiError(
            status_code=400,
            code="TRANSACTION_NOT_DELETED",
            message="Bút toán này hiện không nằm trong Thùng rác (chưa bị hủy).",
        )

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    has_unresolved_warning = bool(
        tx.clarification_question
        and any(w.severity in ("high", "medium") for w in tx.warnings)
    )
    next_status = "needs_review" if has_unresolved_warning else "recorded"
    restored_tx = tx.model_copy(
        update={
            "status": next_status,
            "audit_log": _append_audit(
                tx,
                "restored",
                actor,
                "Khôi phục bút toán từ Thùng rác vào sổ kế toán",
                now_iso,
            ),
            "updated_at": now_iso,
        }
    )
    saved = repo.save_transaction(restored_tx)
    realtime_hub.publish(
        hid,
        "transaction_updated",
        {
            "source": "web",
            "action": "restored",
            "transaction_id": saved.id,
            "counterparty": saved.counterparty or "Giao dịch",
            "amount_vnd": saved.amount_vnd,
            "status": saved.status,
        },
    )
    return saved
