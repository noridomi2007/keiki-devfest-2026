from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from agent.schemas import Transaction
from backend.app.core.errors import ApiError
from backend.app.core.security import require_session, sanitize_prompt_input
from backend.app.models import HouseholdBackupRestoreRequest, HouseholdProfileUpdateRequest
from backend.app.repositories import repo
from backend.app.services.realtime import realtime_hub

router = APIRouter(
    prefix="/api/household",
    tags=["household"],
    dependencies=[Depends(require_session)],
)


@router.patch("/profile")
async def update_household_profile(
    payload: HouseholdProfileUpdateRequest,
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, object]:
    hid = str(session.get("hid", ""))
    existing = dict(repo.get_household(hid) or {})
    updated = {
        **existing,
        "id": hid,
        "name": payload.name.strip() or existing.get("name", "Hộ kinh doanh cá thể"),
        "owner": payload.owner.strip() or existing.get("owner", "Chủ hộ kinh doanh"),
        "tax_code": payload.tax_code.strip(),
        "address": payload.address.strip(),
        "phone": payload.phone.strip() or existing.get("phone", ""),
        "business_sector": payload.business_sector.strip() or "Thương mại & Dịch vụ tổng hợp",
        "revenue_tier": payload.revenue_tier,
        "tax_method": payload.tax_method,
    }
    saved = repo.save_household(hid, updated)
    return {
        "status": "ok",
        "household": saved,
        "message": "Đã cập nhật hồ sơ hộ kinh doanh thành công!",
    }


@router.get("/backup")
async def export_household_backup(
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, object]:
    hid = str(session.get("hid", ""))
    hh = repo.get_household(hid)
    active_txs = repo.list_transactions(household_id=hid)
    rejected_txs = repo.list_transactions(household_id=hid, status="rejected")
    by_id: dict[str, Transaction] = {}
    for t in active_txs + rejected_txs:
        by_id[t.id] = t
    all_txs = [
        t.model_dump()
        for t in sorted(by_id.values(), key=lambda x: (x.date, x.created_at), reverse=True)
    ]
    locks = repo.list_household_locks(hid)
    return {
        "household": hh,
        "transactions": all_txs,
        "locked_periods": locks,
    }


@router.post("/restore")
async def restore_household_backup(
    payload: HouseholdBackupRestoreRequest,
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, object]:
    """Restore transactions, period locks, and safe profile fields from a previously exported JSON backup."""
    from datetime import date as _date
    import re

    hid = str(session.get("hid", ""))
    actor = str(session.get("owner") or "Chủ hộ")
    if not hid:
        raise ApiError(status_code=401, code="UNAUTHORIZED", message="Phiên đăng nhập không hợp lệ.")

    restored_txs = 0
    skipped_conflicts = 0
    skipped_locked = 0
    for raw_tx in payload.transactions:
        if not isinstance(raw_tx, dict):
            continue
        raw_id = str(raw_tx.get("id") or "").strip()
        if not raw_id or not re.match(r"^[a-zA-Z0-9_\-]{1,80}$", raw_id):
            continue

        # CRITICAL TENANT ISOLATION: Never overwrite a transaction belonging to another household
        existing_tx = repo.get_transaction(raw_id)
        if existing_tx is not None and existing_tx.household_id != hid:
            skipped_conflicts += 1
            continue

        # Validate strict ISO calendar date (blocks Zip-Slip via t.date and invalid dates)
        raw_date = str(raw_tx.get("date") or "").strip()
        if not re.match(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$", raw_date):
            continue
        try:
            _date.fromisoformat(raw_date)
        except ValueError:
            continue

        # Prevent bypassing already-locked accounting periods via backup restore
        if repo.is_period_locked(hid, raw_date):
            skipped_locked += 1
            continue

        tx_copy = dict(raw_tx)
        tx_copy["id"] = raw_id
        tx_copy["household_id"] = hid
        tx_copy["date"] = raw_date

        # Enforce amount upper bound
        try:
            amt_int = int(tx_copy.get("amount_vnd") or 0)
        except (TypeError, ValueError):
            continue
        if amt_int <= 0 or amt_int > 100_000_000_000:
            continue
        tx_copy["amount_vnd"] = amt_int

        # Strip foreign document references not owned by this household
        raw_doc_id = tx_copy.get("document_id")
        if raw_doc_id:
            doc_obj = repo.get_document(str(raw_doc_id))
            if not doc_obj or doc_obj.household_id != hid:
                tx_copy["document_id"] = None
        if isinstance(tx_copy.get("linked_document_ids"), list):
            safe_links: list[str] = []
            for lid in tx_copy["linked_document_ids"][:20]:
                doc_obj = repo.get_document(str(lid))
                if doc_obj and doc_obj.household_id == hid:
                    safe_links.append(str(lid))
            tx_copy["linked_document_ids"] = safe_links

        # Sanitize free-text fields against indirect prompt injection
        if tx_copy.get("counterparty") is not None:
            tx_copy["counterparty"] = sanitize_prompt_input(str(tx_copy["counterparty"]), max_len=160) or None
        if tx_copy.get("transcript") is not None:
            tx_copy["transcript"] = sanitize_prompt_input(str(tx_copy["transcript"]), max_len=500) or None
        if tx_copy.get("clarification_question") is not None:
            tx_copy["clarification_question"] = (
                sanitize_prompt_input(str(tx_copy["clarification_question"]), max_len=300) or None
            )
        if isinstance(tx_copy.get("items"), list):
            clean_items: list[dict[str, Any]] = []
            for it in tx_copy["items"][:100]:
                if not isinstance(it, dict):
                    continue
                it_copy = dict(it)
                it_copy["name"] = sanitize_prompt_input(str(it_copy.get("name") or ""), max_len=120) or "Hàng hóa"
                if it_copy.get("unit") is not None:
                    it_copy["unit"] = sanitize_prompt_input(str(it_copy["unit"]), max_len=40) or "Đơn vị"
                clean_items.append(it_copy)
            tx_copy["items"] = clean_items

        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        tx_copy.setdefault("created_at", now_iso)
        tx_copy.setdefault("updated_at", now_iso)

        try:
            tx = Transaction.model_validate(tx_copy)
        except Exception:
            continue
        repo.save_transaction(tx)
        restored_txs += 1

    restored_locks = 0
    for raw_key, lock_val in list(payload.locked_periods.items())[:240]:
        if not isinstance(lock_val, dict):
            continue
        candidate_month = str(lock_val.get("month") or "").strip()
        if not candidate_month and ":" in str(raw_key):
            candidate_month = str(raw_key).split(":", 1)[1].strip()
        elif not candidate_month:
            candidate_month = str(raw_key).strip()
        if re.match(r"^\d{4}-(0[1-9]|1[0-2])$", candidate_month):
            repo.set_period_lock(
                hid,
                candidate_month,
                locked=True,
                actor=sanitize_prompt_input(str(lock_val.get("locked_by") or actor), max_len=80) or actor,
            )
            restored_locks += 1

    if isinstance(payload.household, dict):
        existing = dict(repo.get_household(hid) or {})
        hh_in = payload.household
        rev_tier = str(hh_in.get("revenue_tier") or existing.get("revenue_tier") or "500m_to_3b")
        if rev_tier not in ("under_500m", "500m_to_3b", "over_3b"):
            rev_tier = str(existing.get("revenue_tier") or "500m_to_3b")
        tax_method = str(hh_in.get("tax_method") or existing.get("tax_method") or "percentage_revenue")
        if tax_method not in ("percentage_revenue", "net_income"):
            tax_method = str(existing.get("tax_method") or "percentage_revenue")
        safe_updated = {
            **existing,
            "id": hid,
            "name": sanitize_prompt_input(str(hh_in.get("name") or ""), max_len=120) or existing.get("name", "Hộ kinh doanh cá thể"),
            "owner": sanitize_prompt_input(str(hh_in.get("owner") or ""), max_len=120) or existing.get("owner", "Chủ hộ kinh doanh"),
            "tax_code": sanitize_prompt_input(str(hh_in.get("tax_code") if hh_in.get("tax_code") is not None else existing.get("tax_code", "")), max_len=30),
            "address": sanitize_prompt_input(str(hh_in.get("address") if hh_in.get("address") is not None else existing.get("address", "")), max_len=240),
            "business_sector": sanitize_prompt_input(str(hh_in.get("business_sector") or ""), max_len=120) or existing.get("business_sector", "Thương mại & Dịch vụ tổng hợp"),
            "revenue_tier": rev_tier,
            "tax_method": tax_method,
        }
        repo.save_household(hid, safe_updated)

    if restored_txs or restored_locks:
        realtime_hub.publish(
            hid,
            "transaction_updated",
            {"source": "web", "action": "restored_backup", "counterparty": f"Khôi phục {restored_txs} bút toán"},
        )

    hh_out = dict(repo.get_household(hid) or {})
    hh_out.pop("token_version", None)
    return {
        "status": "ok",
        "restored_transactions": restored_txs,
        "restored_locks": restored_locks,
        "skipped_conflicts": skipped_conflicts,
        "skipped_locked": skipped_locked,
        "household": hh_out,
        "message": f"Đã khôi phục {restored_txs} bút toán và {restored_locks} kỳ khóa sổ từ bản sao lưu JSON.",
    }


@router.get("/events")
async def stream_household_events(
    request: Request,
    session: dict[str, Any] = Depends(require_session),
) -> StreamingResponse:
    """Real-time SSE stream pushing Telegram Bot & cross-device updates to the open Web UI."""
    hid = str(session.get("hid", ""))
    return StreamingResponse(
        realtime_hub.stream(hid, request=request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
