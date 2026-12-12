from __future__ import annotations

import hmac
import html
from typing import Any
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from backend.app.core.config import settings
from backend.app.core.errors import ApiError
from backend.app.core.security import _has_valid_admin_token, get_optional_session, is_loopback_request, require_session
from backend.app.repositories.memory import repo
from backend.app.services.realtime import realtime_hub
from backend.app.services.telegram_bot import telegram_bot_service

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


def _render_connect_page(
    *,
    logged_in: bool,
    household: dict[str, Any] | None = None,
    link: dict[str, Any] | None = None,
    link_code: dict[str, Any] | None = None,
    notice: str = "",
) -> str:
    bot_username = telegram_bot_service.bot_username or "keiki_assistant_bot"
    bot_url = f"https://t.me/{html.escape(bot_username)}"
    hh_name = html.escape(str((household or {}).get("name") or "Hộ kinh doanh cá thể"))
    hh_owner = html.escape(str((household or {}).get("owner") or "Chủ hộ"))
    notice_html = (
        f'<div class="notice">{html.escape(notice)}</div>' if notice else ""
    )

    if not logged_in:
        body = f"""
        <div class="card">
          <h1>Kết nối Telegram Bot Keiki</h1>
          <p class="muted">Bạn cần đăng nhập tài khoản hộ kinh doanh trên Keiki trước khi tạo mã liên kết sổ với <strong>@{html.escape(bot_username)}</strong>.</p>
          <div class="actions">
            <a class="btn primary" href="/#login">Đăng nhập Keiki Web</a>
            <a class="btn outline" href="{bot_url}" target="_blank" rel="noreferrer">Mở @{html.escape(bot_username)} trên Telegram</a>
          </div>
          <p class="tip">Mẹo: Nếu muốn dùng thử ngay trên Telegram, mở bot và gõ <code>/newshop Tên quán của bạn</code>.</p>
        </div>
        """
    elif link:
        tg_name = html.escape(str(link.get("telegram_first_name") or "Người dùng Telegram"))
        tg_user = html.escape(str(link.get("telegram_username") or ""))
        tg_display = f"{tg_name} (@{tg_user})" if tg_user else tg_name
        daily_on = bool(link.get("daily_summary_enabled", True))
        toggle_val = "false" if daily_on else "true"
        toggle_label = (
            f"Tắt tổng kết {settings.telegram_daily_summary_hour}:00"
            if daily_on
            else f"Bật tổng kết {settings.telegram_daily_summary_hour}:00"
        )
        body = f"""
        <div class="card">
          <div class="badge ok">Đã kết nối Telegram</div>
          <h1>Keiki × @{html.escape(bot_username)}</h1>
          <p class="muted">Hộ kinh doanh: <strong>{hh_name}</strong> ({hh_owner})</p>
          <p class="muted">Tài khoản Telegram: <strong>{tg_display}</strong></p>
          {notice_html}
          <div class="actions">
            <a class="btn tg" href="{bot_url}" target="_blank" rel="noreferrer">Mở Telegram Bot</a>
            <form method="post" action="/api/telegram/connect">
              <input type="hidden" name="action" value="toggle_summary" />
              <input type="hidden" name="enabled" value="{toggle_val}" />
              <button class="btn outline" type="submit">{html.escape(toggle_label)}</button>
            </form>
            <form method="post" action="/api/telegram/connect">
              <input type="hidden" name="action" value="unlink" />
              <button class="btn danger" type="submit">Ngắt kết nối</button>
            </form>
          </div>
          <a class="back" href="/">← Quay lại sổ kế toán Keiki</a>
        </div>
        """
    else:
        code_block = ""
        if link_code:
            code = html.escape(str(link_code["code"]))
            deep_link = f"https://t.me/{html.escape(bot_username)}?start={code}"
            code_block = f"""
            <div class="code-box">
              <div class="muted">Bấm nút bên dưới để liên kết tự động hoặc copy lệnh gửi cho bot (hiệu lực 10 phút):</div>
              <div class="code">/link {code}</div>
              <div class="actions">
                <a class="btn tg" href="{deep_link}" target="_blank" rel="noreferrer">Mở Telegram &amp; Liên kết ngay</a>
                <a class="btn outline" href="/api/telegram/connect">Kiểm tra lại trạng thái</a>
              </div>
            </div>
            """
        body = f"""
        <div class="card">
          <div class="badge">Chưa kết nối</div>
          <h1>Kết nối Telegram Bot Keiki</h1>
          <p class="muted">Sổ đang chọn: <strong>{hh_name}</strong> ({hh_owner})</p>
          <p class="muted">Chụp ảnh hóa đơn, ảnh VietQR, ghi âm giọng nói hoặc xuất sổ Excel TT 152 ngay trên Telegram — dữ liệu đồng bộ trực tiếp vào sổ của bạn.</p>
          {notice_html}
          {code_block}
          <div class="actions">
            <form method="post" action="/api/telegram/connect">
              <input type="hidden" name="action" value="generate" />
              <button class="btn primary" type="submit">{'Tạo mã liên kết mới' if link_code else 'Tạo mã kết nối Telegram'}</button>
            </form>
          </div>
          <a class="back" href="/">← Quay lại sổ kế toán Keiki</a>
        </div>
        """

    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Kết nối Telegram Bot — Keiki</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #F6F8FB; color: #111625; margin: 0; padding: 24px; display: flex; min-height: 100vh; align-items: center; justify-content: center; box-sizing: border-box; }}
    .card {{ background: #fff; border: 1px solid #E2E8F0; border-radius: 18px; max-width: 520px; width: 100%; padding: 28px; box-shadow: 0 10px 30px rgba(17,22,37,.06); }}
    h1 {{ font-size: 20px; margin: 10px 0 8px; }}
    .muted {{ color: #475569; font-size: 14px; line-height: 1.5; margin: 6px 0; }}
    .badge {{ display: inline-block; font-size: 12px; font-weight: 700; padding: 4px 10px; border-radius: 999px; background: #E2E8F0; color: #334155; }}
    .badge.ok {{ background: #DCFCE7; color: #0B6E54; }}
    .code-box {{ background: #F8FAFC; border: 1px solid #CBD5E1; border-radius: 12px; padding: 14px; margin: 16px 0; }}
    .code {{ font-family: ui-monospace, monospace; font-size: 18px; font-weight: 800; color: #2E2396; background: #EEF2FF; padding: 10px 12px; border-radius: 8px; margin: 10px 0; letter-spacing: 0.5px; }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 16px; }}
    .btn {{ display: inline-flex; align-items: center; justify-content: center; padding: 10px 16px; border-radius: 10px; font-size: 13px; font-weight: 700; text-decoration: none; cursor: pointer; border: 1px solid transparent; }}
    .btn.primary {{ background: #2E2396; color: #fff; }}
    .btn.tg {{ background: #0088CC; color: #fff; }}
    .btn.outline {{ background: #fff; color: #111625; border-color: #CBD5E1; }}
    .btn.danger {{ background: #FEF2F2; color: #B91C1C; border-color: #FECACA; }}
    .notice {{ background: #ECFDF5; color: #0B6E54; border: 1px solid #A7F3D0; border-radius: 10px; padding: 10px 12px; font-size: 13px; font-weight: 600; margin: 12px 0; }}
    .tip {{ font-size: 12px; color: #64748B; margin-top: 16px; }}
    .back {{ display: inline-block; margin-top: 18px; font-size: 13px; font-weight: 600; color: #2E2396; text-decoration: none; }}
    form {{ margin: 0; }}
  </style>
</head>
<body>{body}</body>
</html>"""


@router.get("/connect", response_class=HTMLResponse)
async def telegram_connect_page(request: Request) -> HTMLResponse:
    session = get_optional_session(request)
    if not session:
        return HTMLResponse(_render_connect_page(logged_in=False))
    hid = str(session.get("hid", ""))
    hh = repo.get_household(hid)
    link = repo.get_telegram_link_by_household(hid)
    return HTMLResponse(_render_connect_page(logged_in=True, household=hh, link=link))


@router.post("/connect", response_class=HTMLResponse)
async def telegram_connect_action(
    request: Request,
    action: str = Form("generate"),
    enabled: str = Form("true"),
) -> HTMLResponse:
    session = get_optional_session(request)
    if not session:
        return HTMLResponse(_render_connect_page(logged_in=False), status_code=401)
    hid = str(session.get("hid", ""))
    owner = str(session.get("owner") or "Chủ hộ")
    hh = repo.get_household(hid)
    notice = ""
    link_code: dict[str, Any] | None = None

    if action == "generate":
        if telegram_bot_service.is_configured:
            link_code = repo.create_telegram_link_code(household_id=hid, owner=owner, ttl_seconds=600)
            notice = "Đã tạo mã liên kết mới (có hiệu lực trong 10 phút)."
        else:
            notice = "Máy chủ chưa cấu hình TELEGRAM_BOT_TOKEN. Vui lòng thiết lập biến môi trường bot trên máy chủ để tạo mã liên kết."
    elif action == "unlink":
        removed = repo.delete_telegram_link_by_household(hid)
        if removed:
            realtime_hub.publish(hid, "telegram_link_changed", {"source": "web", "linked": False})
        notice = "Đã ngắt liên kết Telegram Bot khỏi hộ kinh doanh."
    elif action == "toggle_summary":
        link = repo.get_telegram_link_by_household(hid)
        if link:
            new_val = enabled.strip().lower() == "true"
            link["daily_summary_enabled"] = new_val
            repo.save_telegram_link(str(link["chat_id"]), link)
            notice = "Đã bật tổng kết cuối ngày." if new_val else "Đã tắt tổng kết cuối ngày."

    link = repo.get_telegram_link_by_household(hid)
    return HTMLResponse(
        _render_connect_page(
            logged_in=True,
            household=hh,
            link=link,
            link_code=link_code,
            notice=notice,
        )
    )


class DailySummaryToggleRequest(BaseModel):
    enabled: bool


@router.get("/status")
async def get_telegram_status(
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, object]:
    hid = str(session.get("hid", ""))
    link = repo.get_telegram_link_by_household(hid)
    bot_username = telegram_bot_service.bot_username
    return {
        "configured": telegram_bot_service.is_configured,
        "running": telegram_bot_service.is_running,
        "bot_username": bot_username,
        "bot_url": f"https://t.me/{bot_username}" if bot_username else "",
        "linked": bool(link),
        "telegram_username": (link or {}).get("telegram_username") or "",
        "telegram_first_name": (link or {}).get("telegram_first_name") or "",
        "daily_summary_enabled": bool((link or {}).get("daily_summary_enabled", True)) if link else False,
        "daily_summary_hour": settings.telegram_daily_summary_hour,
        "linked_at": (link or {}).get("linked_at") or None,
    }


@router.post("/link-code")
async def create_telegram_link_code(
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, object]:
    if not telegram_bot_service.is_configured:
        raise ApiError(
            status_code=503,
            code="TELEGRAM_NOT_CONFIGURED",
            message="Máy chủ chưa cấu hình TELEGRAM_BOT_TOKEN.",
        )
    hid = str(session.get("hid", ""))
    owner = str(session.get("owner") or "Chủ hộ")
    rec = repo.create_telegram_link_code(household_id=hid, owner=owner, ttl_seconds=600)
    bot_username = telegram_bot_service.bot_username
    code = str(rec["code"])
    return {
        "code": code,
        "bot_username": bot_username,
        "deep_link": f"https://t.me/{bot_username}?start={code}",
        "command": f"/link {code}",
        "expires_in_seconds": 600,
    }


@router.post("/unlink")
async def unlink_telegram_account(
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, object]:
    hid = str(session.get("hid", ""))
    removed = repo.delete_telegram_link_by_household(hid)
    if removed:
        realtime_hub.publish(hid, "telegram_link_changed", {"source": "web", "linked": False})
    return {
        "status": "ok",
        "unlinked": removed,
        "message": (
            "Đã ngắt liên kết Telegram Bot khỏi hộ kinh doanh."
            if removed
            else "Hộ kinh doanh hiện chưa liên kết Telegram."
        ),
    }


@router.post("/daily-summary")
async def toggle_telegram_daily_summary(
    payload: DailySummaryToggleRequest,
    session: dict[str, Any] = Depends(require_session),
) -> dict[str, object]:
    hid = str(session.get("hid", ""))
    link = repo.get_telegram_link_by_household(hid)
    if not link:
        raise ApiError(
            status_code=400,
            code="TELEGRAM_NOT_LINKED",
            message="Hộ kinh doanh chưa kết nối với Telegram Bot.",
        )
    link["daily_summary_enabled"] = bool(payload.enabled)
    repo.save_telegram_link(str(link["chat_id"]), link)
    return {
        "status": "ok",
        "daily_summary_enabled": bool(payload.enabled),
        "daily_summary_hour": settings.telegram_daily_summary_hour,
    }


@router.post("/daily-summary/dispatch")
async def dispatch_telegram_daily_summaries(request: Request) -> dict[str, object]:
    """Protected endpoint for Google Cloud Scheduler to trigger 21:00 VN daily summaries once across multi-instance Cloud Run."""
    if not _has_valid_admin_token(request):
        raise ApiError(
            status_code=403,
            code="FORBIDDEN_ADMIN_REQUIRED",
            message="Yêu cầu X-Admin-Token hợp lệ để kích hoạt tác vụ tổng kết định kỳ.",
        )
    sent = await telegram_bot_service.run_daily_summaries_if_due()
    return {"status": "ok", "sent_count": sent}


@router.post("/webhook")
async def telegram_webhook(request: Request) -> dict[str, object]:
    """Optional Telegram Webhook receiver for Cloud Run / HTTPS deployments."""
    expected_secret = settings.telegram_webhook_secret
    if expected_secret:
        provided = request.headers.get("x-telegram-bot-api-secret-token", "").strip()
        if not provided or not hmac.compare_digest(provided, expected_secret):
            raise ApiError(
                status_code=403,
                code="INVALID_TELEGRAM_WEBHOOK_SECRET",
                message="Xác thực webhook Telegram không hợp lệ.",
            )
    elif settings.is_cloud_run or not is_loopback_request(request):
        raise ApiError(
            status_code=503,
            code="TELEGRAM_WEBHOOK_SECRET_REQUIRED",
            message="Cần cấu hình TELEGRAM_WEBHOOK_SECRET để xác thực webhook Telegram.",
        )

    try:
        update = await request.json()
    except Exception as exc:
        raise ApiError(
            status_code=400,
            code="INVALID_WEBHOOK_JSON",
            message="Dữ liệu JSON webhook Telegram không hợp lệ.",
        ) from exc
    if isinstance(update, dict):
        await telegram_bot_service.handle_update(update)
    return {"ok": True}
