from __future__ import annotations

import asyncio
from typing import Any
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from backend.app.core.config import vn_month_iso
from backend.app.repositories.memory import repo
from backend.app.core.security import require_session
from backend.app.services.exporter import generate_export_zip, generate_tt152_excel

router = APIRouter(
    prefix="/api/export",
    tags=["export"],
    dependencies=[Depends(require_session)],
)


@router.get("")
async def export_ledger(
    month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    evidence: bool = Query(False),
    session: dict[str, Any] = Depends(require_session),
) -> Response:
    hid = str(session.get("hid", ""))
    target_month = month or vn_month_iso()
    if evidence:
        zip_bytes = await asyncio.to_thread(
            generate_export_zip,
            repo=repo,
            month=target_month,
            household_id=hid,
        )
        filename = f"Keiki_SoKeToan_KemChungTu_{target_month}.zip"
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    xlsx_bytes = await asyncio.to_thread(
        generate_tt152_excel,
        repo=repo,
        month=target_month,
        household_id=hid,
    )
    filename = f"Keiki_SoKeToan_{target_month}.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
