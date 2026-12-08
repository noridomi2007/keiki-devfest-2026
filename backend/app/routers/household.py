from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from backend.app.core.security import require_session
from backend.app.models import HouseholdProfileUpdateRequest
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
    all_txs = [t.model_dump() for t in active_txs] + [t.model_dump() for t in rejected_txs]
    locks = repo.list_locked_periods(hid)
    return {
        "household": hh,
        "transactions": all_txs,
        "locked_periods": locks,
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
