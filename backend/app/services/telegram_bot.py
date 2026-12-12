from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from agent.api import process_document
from agent.normalize import normalize_text, parse_vnd_amount
from agent.schemas import AgentContext, AgentSettings, AuditLogEntry, DocumentKind, DocumentRef, Transaction
from backend.app.core.config import settings
from backend.app.core.errors import ApiError
from backend.app.core.security import (
    rate_limiter,
    sanitize_prompt_input,
    strip_image_exif,
    validate_file_security,
)
from backend.app.models import DocumentRecord
from backend.app.repositories.memory import MemoryRepo, repo as default_repo
from backend.app.routers.agent_chat import run_agent_chat_for_household
from backend.app.routers.tts import synthesize_vietnamese_tts_bytes
from backend.app.services.exporter import generate_export_zip, generate_tt152_excel
from backend.app.services.realtime import realtime_hub
from backend.app.services.report import build_report
from backend.app.services.storage import storage_service

logger = logging.getLogger(__name__)

VN_TZ = timezone(timedelta(hours=7))

_UNRESOLVED_ORIGINAL_WARNINGS = {"PRICE_ANOMALY", "TOTAL_MISMATCH", "TAX_CODE_NOT_FOUND"}

_TAX_GROUP_LABELS: dict[str, str] = {
    "phan_phoi_hang_hoa": "Phân phối hàng hóa (1,5%)",
    "san_xuat_van_tai_an_uong": "Sản xuất / Vận tải / F&B (4,5%)",
    "dich_vu_xay_dung": "Dịch vụ / Xây dựng (7%)",
    "cho_thue_tai_san": "Cho thuê tài sản (10%)",
    "kinh_doanh_khac": "Kinh doanh khác (3%)",
    "khong_tinh_thue": "Chi phí kinh doanh (S2c-HKD)",
}

_BOT_COMMANDS = [
    {"command": "start", "description": "Bắt đầu & xem trạng thái kết nối"},
    {"command": "today", "description": "Tổng kết thu chi hôm nay"},
    {"command": "month", "description": "Báo cáo doanh thu, chi phí & thuế tháng"},
    {"command": "pending", "description": "Xem & duyệt các chứng từ cần hỏi lại"},
    {"command": "export", "description": "Xuất sổ Excel TT 152 hoặc gói ZIP ảnh gốc"},
    {"command": "ghi", "description": "Ghi nhanh giao dịch (VD: /ghi bán 10 tô mì 350k)"},
    {"command": "ask", "description": "Hỏi Trợ lý Kế toán AI Keiki"},
    {"command": "summary", "description": "Bật/tắt báo cáo cuối ngày lúc 21:00"},
    {"command": "link", "description": "Liên kết với tài khoản web bằng mã 8 ký tự"},
    {"command": "newshop", "description": "Tạo sổ hộ kinh doanh mới ngay trên Telegram"},
    {"command": "whoami", "description": "Xem thông tin hộ kinh doanh đang liên kết"},
    {"command": "unlink", "description": "Ngắt liên kết Telegram khỏi sổ hiện tại"},
    {"command": "help", "description": "Hướng dẫn sử dụng Keiki Bot"},
]

_QUESTION_CUES = (
    "bao nhieu",
    "may tram",
    "thue",
    "bao cao",
    "tong ket",
    "tinh hinh",
    "loi nhuan",
    "lai bao nhieu",
    "chi nhieu",
    "ton nhat",
    "tang gia",
    "bat thuong",
    "nguong",
    "vay von",
    "ho so",
    "so sach",
    "mau so",
    "gop ",
    "trung ",
    "cho duyet",
    "can hoi",
    "thong tu",
    "152",
)

_TX_ENTRY_CUES = (
    "ban ",
    "moi ban",
    "nhap ",
    "moi nhap",
    "moi lay",
    "lay ",
    "mua ",
    "chi ",
    "thu ",
    "tra tien",
    "thanh toan",
    "chuyen khoan",
    "vietqr",
    "khach tra",
    "tien dien",
    "tien nuoc",
    "thue mat bang",
    "ship ",
    "giao hang",
)

_ALLOWED_TG_MIMES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".mp4",
    "audio/wav": ".wav",
    "audio/webm": ".webm",
}

_MIME_ALIASES: dict[str, str] = {
    "image/jpg": "image/jpeg",
    "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/mp3": "audio/mpeg",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "application/ogg": "audio/ogg",
}


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=False)


def _fmt_vnd(amount: int) -> str:
    return f"{int(amount):,}".replace(",", ".") + " đ"


def _fmt_date_vi(iso_date: str) -> str:
    clean = (iso_date or "")[:10]
    parts = clean.split("-")
    if len(parts) == 3:
        return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return clean


def _vn_now() -> datetime:
    return datetime.now(VN_TZ)


def _truncate_html_safe(text: str, limit: int = 3900) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n..."


def _looks_like_transaction_entry(raw_text: str) -> bool:
    """Heuristic distinguishing quick transaction dictation from AI Copilot questions."""
    stripped = (raw_text or "").strip()
    if not stripped or stripped.endswith("?"):
        return False
    norm = normalize_text(stripped)
    if any(cue in norm for cue in _QUESTION_CUES):
        return False
    has_digit_or_amount = bool(
        re.search(r"\d", norm)
        or any(w in norm for w in ("tram", "nghin", "ngan", "trieu", "cu ", "xi "))
    )
    if not has_digit_or_amount:
        return False
    return any(cue in norm for cue in _TX_ENTRY_CUES)


def _parse_edited_amount_vnd(raw_text: str) -> int | None:
    """Parse user-typed VND amount such as '450000', '450.000 đ', '450k', '1.2tr', 'hai trăm ngàn'."""
    text = (raw_text or "").strip()
    if not text:
        return None
    # Direct integer / formatted digits like 450000 or 450.000 or 450,000
    digits_only = re.sub(r"[\s\.,đdVNDvnd]+", "", text)
    if digits_only.isdigit():
        val = int(digits_only)
        return val if 100 <= val <= 100_000_000_000 else None
    parsed = parse_vnd_amount(text)
    if parsed and 100 <= parsed <= 100_000_000_000:
        return int(parsed)
    return None


class TelegramBotService:
    """
    Integrated Telegram Bot for Keiki:
    - Long Polling (local / VPS) + Webhook endpoint (Cloud Run)
    - Multimodal receipt / VietQR photo & voice note / quick text ingestion
    - Interactive Inline Keyboard audit confirmation, duplicate merging, amount editing & Vietnamese TTS audio
    - /today, /month, /pending, /export (.xlsx & .zip), AI Copilot Q&A
    - Daily 21:00 VN summary scheduler & proactive Circular 152 revenue threshold alerts
    """

    def __init__(self, repository: MemoryRepo | None = None) -> None:
        self.repo: MemoryRepo = repository or default_repo
        self._client: httpx.AsyncClient | None = None
        self._polling_task: asyncio.Task[Any] | None = None
        self._scheduler_task: asyncio.Task[Any] | None = None
        self._stop_event: asyncio.Event | None = None
        self._offset: int = 0
        self._bot_username: str = settings.telegram_bot_username or "keiki_assistant_bot"
        self._bot_name: str = "Keiki"
        self._running: bool = False
        self._chat_locks: dict[str, asyncio.Lock] = {}
        self._update_tasks: set[asyncio.Task[Any]] = set()
        self._update_sem: asyncio.Semaphore = asyncio.Semaphore(16)
        # chat_id -> {"tx_id": str, "expires_at": float}
        self._pending_edits: dict[str, dict[str, Any]] = {}

    def _redact_secret(self, text: Any) -> str:
        raw = str(text or "")
        tok = self.token
        if tok:
            raw = raw.replace(tok, "[REDACTED_BOT_TOKEN]")
        return re.sub(r"bot\d+:[A-Za-z0-9_\-]+", "bot[REDACTED_BOT_TOKEN]", raw)

    def _prune_pending_edits(self) -> None:
        now_ts = datetime.now(timezone.utc).timestamp()
        expired = [k for k, v in self._pending_edits.items() if float(v.get("expires_at", 0)) < now_ts]
        for k in expired:
            self._pending_edits.pop(k, None)
        while len(self._pending_edits) > 2000:
            self._pending_edits.pop(next(iter(self._pending_edits)), None)

    @property
    def token(self) -> str:
        return (settings.telegram_bot_token or "").strip()

    @property
    def is_configured(self) -> bool:
        return bool(self.token)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def bot_username(self) -> str:
        return self._bot_username

    def _api_url(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self.token}/{method}"

    def _file_url(self, file_path: str) -> str:
        return f"https://api.telegram.org/file/bot{self.token}/{file_path}"

    def _get_chat_lock(self, chat_id: str) -> asyncio.Lock:
        if len(self._chat_locks) > 5000:
            idle = [k for k, lk in self._chat_locks.items() if not lk.locked()]
            for k in idle[:2500]:
                self._chat_locks.pop(k, None)
        lock = self._chat_locks.get(chat_id)
        if lock is None:
            lock = asyncio.Lock()
            self._chat_locks[chat_id] = lock
        return lock

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(40.0, connect=10.0))
        return self._client

    # ------------------------------------------------------------------
    # Low-level Telegram HTTP API wrappers
    # ------------------------------------------------------------------

    async def api_call(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if not self.token:
            return {"ok": False, "description": "TELEGRAM_BOT_TOKEN not configured"}
        client = await self._get_client()
        kwargs: dict[str, Any] = {}
        if timeout is not None:
            kwargs["timeout"] = timeout
        if files is not None:
            kwargs["files"] = files
            kwargs["data"] = data or {}
        else:
            kwargs["json"] = payload or {}
        try:
            resp = await client.post(self._api_url(method), **kwargs)
            return resp.json()
        except Exception as exc:
            safe_err = self._redact_secret(exc)
            logger.warning("Telegram API %s error (%s): %s", method, type(exc).__name__, safe_err)
            return {"ok": False, "description": safe_err}

    async def send_message(
        self,
        chat_id: str | int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "HTML",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "text": _truncate_html_safe(text),
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = await self.api_call("sendMessage", payload=payload)
        if not res.get("ok") and parse_mode == "HTML":
            # Fallback to plain text if HTML formatting ever fails
            payload.pop("parse_mode", None)
            payload["text"] = re.sub(r"<[^>]+>", "", payload["text"])
            res = await self.api_call("sendMessage", payload=payload)
        return res

    async def edit_message_text(
        self,
        chat_id: str | int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "message_id": message_id,
            "text": _truncate_html_safe(text),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return await self.api_call("editMessageText", payload=payload)

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: str = "",
        show_alert: bool = False,
    ) -> dict[str, Any]:
        return await self.api_call(
            "answerCallbackQuery",
            payload={
                "callback_query_id": callback_query_id,
                "text": text[:190],
                "show_alert": show_alert,
            },
        )

    async def send_chat_action(self, chat_id: str | int, action: str = "typing") -> None:
        await self.api_call("sendChatAction", payload={"chat_id": str(chat_id), "action": action})

    async def send_document(
        self,
        chat_id: str | int,
        filename: str,
        content: bytes,
        mime_type: str,
        caption: str = "",
    ) -> dict[str, Any]:
        data: dict[str, Any] = {"chat_id": str(chat_id), "parse_mode": "HTML"}
        if caption:
            data["caption"] = caption[:1000]
        return await self.api_call(
            "sendDocument",
            data=data,
            files={"document": (filename, content, mime_type)},
            timeout=60.0,
        )

    async def send_audio(
        self,
        chat_id: str | int,
        filename: str,
        content: bytes,
        title: str = "Keiki hỏi lại",
        caption: str = "",
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "chat_id": str(chat_id),
            "title": title[:64],
            "performer": "Trợ lý AI Keiki",
            "parse_mode": "HTML",
        }
        if caption:
            data["caption"] = caption[:1000]
        return await self.api_call(
            "sendAudio",
            data=data,
            files={"audio": (filename, content, "audio/mpeg")},
            timeout=30.0,
        )

    async def download_file(self, file_id: str) -> tuple[bytes, str] | None:
        info = await self.api_call("getFile", payload={"file_id": file_id})
        if not info.get("ok"):
            return None
        file_path = str((info.get("result") or {}).get("file_path") or "").strip()
        if not file_path:
            return None
        max_bytes = settings.max_upload_mb * 1024 * 1024
        file_size = int((info.get("result") or {}).get("file_size") or 0)
        if file_size > max_bytes:
            raise ValueError(f"Tệp quá lớn ({file_size // (1024 * 1024)} MB). Giới hạn tối đa {settings.max_upload_mb} MB.")
        client = await self._get_client()
        try:
            resp = await client.get(self._file_url(file_path), timeout=30.0)
        except Exception as exc:
            logger.warning("Telegram file download failed (%s): %s", type(exc).__name__, self._redact_secret(exc))
            return None
        if resp.status_code != 200:
            return None
        if len(resp.content) > max_bytes:
            raise ValueError(f"Tệp vượt quá giới hạn tối đa {settings.max_upload_mb} MB.")
        return resp.content, file_path

    # ------------------------------------------------------------------
    # Lifecycle (Startup, Long Polling, Daily Summary Scheduler, Shutdown)
    # ------------------------------------------------------------------

    async def start(self) -> None:
        if not self.token:
            logger.info("Telegram Bot skipped: TELEGRAM_BOT_TOKEN not configured.")
            return
        if self._running:
            return

        me = await self.api_call("getMe")
        if not me.get("ok"):
            logger.warning("Telegram Bot getMe failed: %s", me.get("description"))
            return

        res = me.get("result") or {}
        if res.get("username"):
            self._bot_username = str(res["username"])
        if res.get("first_name"):
            self._bot_name = str(res["first_name"])

        await self.api_call("setMyCommands", payload={"commands": _BOT_COMMANDS})
        self._stop_event = asyncio.Event()
        self._running = True

        if settings.telegram_enable_polling:
            # Ensure no stale webhook blocks getUpdates polling
            await self.api_call("deleteWebhook", payload={"drop_pending_updates": False})
            self._polling_task = asyncio.create_task(self._polling_loop(), name="keiki-telegram-polling")
            logger.info("Telegram Bot @%s started in Long Polling mode.", self._bot_username)
        else:
            logger.info("Telegram Bot @%s initialized in Webhook mode.", self._bot_username)

        if not settings.is_cloud_run:
            self._scheduler_task = asyncio.create_task(
                self._daily_summary_loop(), name="keiki-telegram-daily-summary"
            )
        else:
            logger.info(
                "Telegram in-process daily summary loop disabled on Cloud Run; "
                "use Cloud Scheduler -> POST /api/telegram/daily-summary/dispatch."
            )

    async def stop(self) -> None:
        self._running = False
        if self._stop_event:
            self._stop_event.set()
        for task in (self._polling_task, self._scheduler_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._polling_task = None
        self._scheduler_task = None
        if self._update_tasks:
            in_flight = list(self._update_tasks)
            for t in in_flight:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*in_flight, return_exceptions=True)
            self._update_tasks.clear()
        if self._client and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def _polling_loop(self) -> None:
        while self._running and self._stop_event and not self._stop_event.is_set():
            try:
                res = await self.api_call(
                    "getUpdates",
                    payload={
                        "offset": self._offset,
                        "timeout": 25,
                        "allowed_updates": ["message", "callback_query"],
                    },
                    timeout=35.0,
                )
                if res.get("ok"):
                    updates = res.get("result") or []
                    for upd in updates:
                        upd_id = int(upd.get("update_id", 0))
                        if upd_id >= self._offset:
                            self._offset = upd_id + 1
                        task = asyncio.create_task(self._safe_handle_update(upd))
                        self._update_tasks.add(task)
                        task.add_done_callback(self._update_tasks.discard)
                else:
                    desc = str(res.get("description") or "")
                    if "Conflict" in desc:
                        logger.warning("Telegram getUpdates conflict (another instance polling): %s", desc)
                        await asyncio.sleep(5.0)
                    else:
                        await asyncio.sleep(2.0)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Telegram polling loop error: %s", exc)
                await asyncio.sleep(3.0)

    async def _safe_handle_update(self, update: dict[str, Any]) -> None:
        async with self._update_sem:
            try:
                await self.handle_update(update)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "Unhandled error processing Telegram update (%s): %s",
                    type(exc).__name__,
                    self._redact_secret(exc),
                )

    async def _daily_summary_loop(self) -> None:
        while self._running and self._stop_event and not self._stop_event.is_set():
            try:
                await self.run_daily_summaries_if_due()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Telegram daily summary scheduler error: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
            except asyncio.TimeoutError:
                continue

    async def run_daily_summaries_if_due(self, now_vn: datetime | None = None) -> int:
        """Send 21:00 Vietnam time daily recap to all opted-in linked households (once per day)."""
        now = now_vn or _vn_now()
        target_hour = max(0, min(23, int(settings.telegram_daily_summary_hour)))
        if now.hour != target_hour:
            return 0
        today_str = now.strftime("%Y-%m-%d")
        sent_count = 0
        for link in self.repo.list_telegram_links():
            if not link.get("daily_summary_enabled", True):
                continue
            if link.get("last_summary_date") == today_str:
                continue
            chat_id = str(link.get("chat_id") or "")
            hid = str(link.get("household_id") or "")
            if not chat_id or not hid:
                continue
            msg, markup = self._build_today_summary(hid, today_str, is_nightly=True)
            send_res = await self.send_message(chat_id, msg, reply_markup=markup)
            if send_res.get("ok"):
                link["last_summary_date"] = today_str
                self.repo.save_telegram_link(chat_id, link)
                sent_count += 1
        return sent_count

    # ------------------------------------------------------------------
    # Update Dispatcher
    # ------------------------------------------------------------------

    async def handle_update(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            cq = update["callback_query"]
            chat_id = str(((cq.get("message") or {}).get("chat") or {}).get("id") or "")
            if not chat_id:
                return
            async with self._get_chat_lock(chat_id):
                await self._handle_callback_query(cq)
            return

        message = update.get("message")
        if not message:
            return
        chat = message.get("chat") or {}
        if chat.get("type") != "private":
            return
        chat_id = str(chat.get("id") or "")
        if not chat_id:
            return
        async with self._get_chat_lock(chat_id):
            await self._handle_message(message)

    # ------------------------------------------------------------------
    # Message Routing
    # ------------------------------------------------------------------

    async def _handle_message(self, message: dict[str, Any]) -> None:
        chat_id = str((message.get("chat") or {}).get("id") or "")
        user = message.get("from") or {}
        user_name = " ".join(
            p for p in [str(user.get("first_name") or "").strip(), str(user.get("last_name") or "").strip()] if p
        ) or str(user.get("username") or "Chủ hộ")
        username = str(user.get("username") or "").strip()

        text = str(message.get("text") or "").strip()
        caption = str(message.get("caption") or "").strip()

        # 1. Slash commands
        if text.startswith("/"):
            cmd_token, _, rest = text.partition(" ")
            cmd = cmd_token.split("@", 1)[0].lower()
            arg = rest.strip()
            await self._handle_command(chat_id, cmd, arg, user_name, username)
            return

        # 2. Ensure account is linked before processing media/text
        link = self.repo.get_telegram_link_by_chat(chat_id)
        if not link:
            await self._send_unlinked_prompt(chat_id)
            return

        hid = str(link["household_id"])
        actor = f"Telegram Bot ({user_name})"

        # 3. Photos (single or album)
        if message.get("photo"):
            photos = message["photo"]
            best_photo = max(photos, key=lambda p: int(p.get("file_size") or 0))
            await self._handle_media_upload(
                chat_id=chat_id,
                hid=hid,
                actor=actor,
                file_id=str(best_photo["file_id"]),
                mime_type="image/jpeg",
                kind=self._infer_image_kind(caption),
                filename=f"telegram_photo_{best_photo.get('file_unique_id', 'img')}.jpg",
            )
            return

        # 4. Document (image or audio file sent as file)
        if message.get("document"):
            doc = message["document"]
            raw_mime = str(doc.get("mime_type") or "").split(";")[0].strip().lower()
            raw_mime = _MIME_ALIASES.get(raw_mime, raw_mime)
            if raw_mime in _ALLOWED_TG_MIMES:
                kind: DocumentKind = (
                    "audio" if raw_mime.startswith("audio/") else self._infer_image_kind(caption)
                )
                await self._handle_media_upload(
                    chat_id=chat_id,
                    hid=hid,
                    actor=actor,
                    file_id=str(doc["file_id"]),
                    mime_type=raw_mime,
                    kind=kind,
                    filename=str(doc.get("file_name") or "telegram_file"),
                )
            else:
                await self.send_message(
                    chat_id,
                    "⚠️ Keiki hiện chỉ hỗ trợ ảnh hóa đơn/VietQR (JPG, PNG, WebP) hoặc ghi âm (OGG, MP3, M4A, WAV).",
                )
            return

        # 5. Voice note (OGG Opus)
        if message.get("voice"):
            voice = message["voice"]
            raw_mime = str(voice.get("mime_type") or "audio/ogg").split(";")[0].strip().lower()
            raw_mime = _MIME_ALIASES.get(raw_mime, raw_mime)
            if raw_mime not in _ALLOWED_TG_MIMES:
                raw_mime = "audio/ogg"
            await self._handle_media_upload(
                chat_id=chat_id,
                hid=hid,
                actor=actor,
                file_id=str(voice["file_id"]),
                mime_type=raw_mime,
                kind="audio",
                filename=f"voice_{voice.get('file_unique_id', 'note')}.ogg",
            )
            return

        # 6. Audio attachment
        if message.get("audio"):
            audio = message["audio"]
            raw_mime = str(audio.get("mime_type") or "audio/mpeg").split(";")[0].strip().lower()
            raw_mime = _MIME_ALIASES.get(raw_mime, raw_mime)
            if raw_mime not in _ALLOWED_TG_MIMES:
                raw_mime = "audio/mpeg"
            await self._handle_media_upload(
                chat_id=chat_id,
                hid=hid,
                actor=actor,
                file_id=str(audio["file_id"]),
                mime_type=raw_mime,
                kind="audio",
                filename=str(audio.get("file_name") or "voice_audio.mp3"),
            )
            return

        # 7. Plain text: check edit-amount state first, then smart intent routing
        if text:
            pending_edit = self._pending_edits.get(chat_id)
            if pending_edit:
                if datetime.now(timezone.utc).timestamp() <= float(pending_edit.get("expires_at", 0)):
                    await self._complete_edit_amount(chat_id, hid, actor, str(pending_edit["tx_id"]), text)
                    return
                self._pending_edits.pop(chat_id, None)

            if _looks_like_transaction_entry(text):
                await self._handle_text_transaction(chat_id, hid, actor, text)
            else:
                await self._handle_copilot_question(chat_id, hid, actor, text)

    @staticmethod
    def _infer_image_kind(caption: str) -> DocumentKind:
        norm = normalize_text(caption)
        if any(k in norm for k in ("vietqr", "chuyen khoan", "ck", "transfer", "bien lai ck", "mb", "vcb", "tcb")):
            return "transfer"
        return "image"

    # ------------------------------------------------------------------
    # Command Handlers
    # ------------------------------------------------------------------

    async def _handle_command(
        self,
        chat_id: str,
        cmd: str,
        arg: str,
        user_name: str,
        username: str,
    ) -> None:
        if cmd == "/cancel":
            if self._pending_edits.pop(chat_id, None):
                await self.send_message(chat_id, "✅ Đã hủy thao tác sửa số tiền.")
            else:
                await self.send_message(chat_id, "Hiện không có thao tác nào đang chờ.")
            return

        if cmd == "/start":
            if arg:
                await self._link_with_code(chat_id, arg, user_name, username)
                return
            link = self.repo.get_telegram_link_by_chat(chat_id)
            if link:
                hh = self.repo.get_household(str(link["household_id"])) or {}
                shop_name = hh.get("name") or "Hộ kinh doanh cá thể"
                await self.send_message(
                    chat_id,
                    (
                        f"👋 <b>Chào mừng {_esc(user_name)} quay lại Keiki!</b>\n"
                        f"🏪 Sổ đang kết nối: <b>{_esc(shop_name)}</b>\n\n"
                        "📸 <b>Gửi ảnh hóa đơn / VietQR</b> hoặc 🎤 <b>gửi Voice Note</b> trực tiếp vào đây để ghi sổ tự động.\n"
                        "💬 Hoặc nhắn câu hỏi như: <i>\"Tháng này chi nhiều nhất khoản gì?\"</i>"
                    ),
                    reply_markup=self._main_menu_keyboard(),
                )
            else:
                await self._send_unlinked_prompt(chat_id)
            return

        if cmd == "/link":
            if not arg:
                await self.send_message(
                    chat_id,
                    (
                        "🔗 <b>Cách liên kết sổ Web Keiki:</b>\n"
                        "1. Mở web Keiki → Bấm <b>Hồ sơ HKD</b> (hoặc <b>Điện thoại / QR</b>)\n"
                        "2. Chọn <b>Tạo mã kết nối Telegram</b>\n"
                        "3. Bấm thẳng đường link hoặc gõ lệnh: <code>/link MÃ_8_KÝ_TỰ</code>"
                    ),
                )
                return
            await self._link_with_code(chat_id, arg, user_name, username)
            return

        if cmd == "/newshop":
            shop_name = sanitize_prompt_input(arg, max_len=120) or f"Quán của {user_name}"
            hid = f"tg_{hashlib.sha256(chat_id.encode('utf-8')).hexdigest()[:12]}"
            existing_hh = self.repo.get_household(hid)
            hh_info = {
                **(existing_hh if existing_hh and existing_hh.get("id") == hid else {}),
                "id": hid,
                "name": shop_name,
                "owner": user_name,
                "phone": "",
                "tax_code": "",
                "address": "Việt Nam",
                "auth_method": "telegram",
            }
            self.repo.save_household(hid, hh_info)
            self.repo.save_telegram_link(
                chat_id,
                {
                    "household_id": hid,
                    "telegram_username": username,
                    "telegram_first_name": user_name,
                    "daily_summary_enabled": True,
                },
            )
            await self.send_message(
                chat_id,
                (
                    f"✅ <b>Đã mở sổ riêng trên Telegram cho: {_esc(shop_name)}</b>\n"
                    f"🔐 Mã sổ cô lập: <code>{_esc(hid)}</code>\n\n"
                    "Từ bây giờ bạn có thể:\n"
                    "• 📸 Gửi ảnh hóa đơn / ảnh chuyển khoản VietQR\n"
                    "• 🎤 Ghi âm giọng nói hoặc gõ <code>/ghi bán 10 tô mì Quảng 350k</code>\n"
                    "• 📊 Xem báo cáo với /today, /month, /export\n\n"
                    "<i>(Sau này nếu muốn đồng bộ với sổ trên web, chỉ cần dùng lệnh /link MÃ_LIÊN_KẾT.)</i>"
                ),
                reply_markup=self._main_menu_keyboard(),
            )
            return

        if cmd == "/help":
            await self.send_message(
                chat_id,
                (
                    "📘 <b>Hướng dẫn dùng Trợ lý Kế toán Keiki trên Telegram</b>\n\n"
                    "<b>1. Ghi sổ siêu tốc tại quầy:</b>\n"
                    "• 📸 Chụp/gửi 1 hoặc nhiều ảnh hóa đơn giấy, ảnh chuyển khoản VietQR\n"
                    "• 🎤 Gửi Voice Note (hiểu cả giọng phương ngữ Miền Trung)\n"
                    "• ✍️ Gõ trực tiếp hoặc dùng <code>/ghi Mới bán 15 tô mì Quảng tiền mặt 525k</code>\n\n"
                    "<b>2. Kiểm toán & Xác nhận chủ động:</b>\n"
                    "• Tự phát hiện trùng chéo Hóa đơn ↔ VietQR, tăng giá >30%, lệch tổng tiền\n"
                    "• Bấm nút ngay dưới tin nhắn để Duyệt / Gộp bill / Sửa tiền / Nghe Keiki đọc\n\n"
                    "<b>3. Tra cứu, Báo cáo & Xuất sổ TT 152:</b>\n"
                    "• /today — Tổng kết thu chi hôm nay\n"
                    "• /month — Báo cáo tháng & ước tính thuế (VD: <code>/month 2026-12</code>)\n"
                    "• /pending — Danh sách chứng từ đang chờ duyệt\n"
                    "• /export — Tải file Excel 5 sheets TT 152 hoặc gói ZIP kèm ảnh gốc\n"
                    "• /ask — Hỏi đáp AI Copilot (VD: <code>/ask tháng này chi nhiều nhất khoản gì?</code>)\n\n"
                    "<b>4. Cài đặt & Tài khoản:</b>\n"
                    "• /summary — Bật/tắt tổng kết cuối ngày lúc 21:00\n"
                    "• /link <code>MÃ</code> — Liên kết với tài khoản web Keiki\n"
                    "• /newshop <code>Tên quán</code> — Tạo sổ riêng ngay trên Telegram\n"
                    "• /whoami • /unlink"
                ),
            )
            return

        # Commands below require a linked household
        link = self.repo.get_telegram_link_by_chat(chat_id)
        if not link:
            await self._send_unlinked_prompt(chat_id)
            return

        hid = str(link["household_id"])
        actor = f"Telegram Bot ({user_name})"

        if cmd == "/whoami":
            hh = self.repo.get_household(hid) or {}
            quota = self.repo.get_quota_summary(hid)
            daily_status = "Bật (21:00 hằng ngày)" if link.get("daily_summary_enabled", True) else "Đang tắt"
            await self.send_message(
                chat_id,
                (
                    "🏪 <b>Thông tin Hộ kinh doanh đang liên kết</b>\n"
                    f"• Tên quán/HKD: <b>{_esc(hh.get('name') or 'Hộ kinh doanh cá thể')}</b>\n"
                    f"• Chủ hộ: {_esc(hh.get('owner') or user_name)}\n"
                    f"• Mã số thuế: <code>{_esc(hh.get('tax_code') or 'Chưa cập nhật')}</code>\n"
                    f"• Mã sổ cô lập: <code>{_esc(hid)}</code>\n"
                    f"• Tổng kết 21:00: <b>{daily_status}</b>\n"
                    f"• Hạn mức AI tháng {quota['month']}: "
                    f"Quét {quota['ai_scans_used']}/{quota['ai_scans_limit']} • "
                    f"Hỏi AI {quota['ai_chats_used']}/{quota['ai_chats_limit']}"
                ),
            )
            return

        if cmd == "/unlink":
            self.repo.delete_telegram_link(chat_id)
            self._pending_edits.pop(chat_id, None)
            realtime_hub.publish(hid, "telegram_link_changed", {"source": "telegram", "linked": False})
            await self.send_message(
                chat_id,
                "🔓 Đã ngắt liên kết Telegram khỏi sổ hộ kinh doanh. Dữ liệu sổ sách của bạn vẫn được giữ nguyên trên hệ thống.\nDùng /link <code>MÃ</code> hoặc /newshop để kết nối lại bất cứ lúc nào.",
            )
            return

        if cmd == "/today":
            today_str = _vn_now().strftime("%Y-%m-%d")
            msg, markup = self._build_today_summary(hid, today_str, is_nightly=False)
            await self.send_message(chat_id, msg, reply_markup=markup)
            return

        if cmd == "/month":
            month_str = self._parse_month_arg(arg)
            await self.send_chat_action(chat_id, "typing")
            msg, markup = await self._build_month_report(hid, month_str)
            await self.send_message(chat_id, msg, reply_markup=markup)
            return

        if cmd == "/pending":
            await self._send_pending_list(chat_id, hid)
            return

        if cmd == "/export":
            month_str = self._parse_month_arg(arg)
            await self.send_message(
                chat_id,
                (
                    f"📤 <b>Xuất sổ kế toán chuẩn TT 152/2025/TT-BTC — Tháng {_esc(month_str)}</b>\n"
                    "Chọn định dạng bạn muốn tải ngay về Telegram:"
                ),
                reply_markup={
                    "inline_keyboard": [
                        [
                            {
                                "text": f"📊 File Excel (.xlsx) {month_str}",
                                "callback_data": f"exp:xlsx:{month_str}",
                            }
                        ],
                        [
                            {
                                "text": f"📦 Gói ZIP Sổ + Ảnh chứng từ gốc ({month_str})",
                                "callback_data": f"exp:zip:{month_str}",
                            }
                        ],
                    ]
                },
            )
            return

        if cmd == "/summary":
            arg_low = arg.lower()
            if arg_low in ("on", "bat", "bật", "1", "true"):
                new_val = True
            elif arg_low in ("off", "tat", "tắt", "0", "false"):
                new_val = False
            else:
                new_val = not bool(link.get("daily_summary_enabled", True))
            link["daily_summary_enabled"] = new_val
            self.repo.save_telegram_link(chat_id, link)
            hour = int(settings.telegram_daily_summary_hour)
            if new_val:
                await self.send_message(
                    chat_id,
                    f"🔔 Đã <b>BẬT</b> thông báo tổng kết thu chi tự động lúc <b>{hour:02d}:00</b> hằng ngày (giờ VN).",
                )
            else:
                await self.send_message(chat_id, "🔕 Đã <b>TẮT</b> thông báo tổng kết cuối ngày.")
            return

        if cmd == "/ghi":
            if not arg:
                await self.send_message(
                    chat_id,
                    "✍️ Nhập nội dung giao dịch sau lệnh <code>/ghi</code>.\nVí dụ: <code>/ghi Mới bán 12 tô mì Quảng tiền mặt 420k</code>",
                )
                return
            await self._handle_text_transaction(chat_id, hid, actor, arg)
            return

        if cmd == "/ask":
            if not arg:
                await self.send_message(
                    chat_id,
                    "💬 Nhập câu hỏi sau lệnh <code>/ask</code>.\nVí dụ: <code>/ask Tháng này thuế tạm tính là bao nhiêu?</code>",
                )
                return
            await self._handle_copilot_question(chat_id, hid, actor, arg)
            return

        await self.send_message(chat_id, "❓ Lệnh chưa được hỗ trợ. Gõ /help để xem danh sách các lệnh của Keiki.")

    async def _send_unlinked_prompt(self, chat_id: str) -> None:
        await self.send_message(
            chat_id,
            (
                "👋 <b>Xin chào! Tôi là Keiki — Trợ lý AI Kế toán cho Hộ Kinh Doanh.</b>\n\n"
                "🔒 Để đảm bảo nguyên tắc <b>\"Sổ ai nấy giữ\"</b>, bạn cần liên kết Telegram với sổ hộ kinh doanh trước:\n\n"
                "<b>Cách 1 (Khuyên dùng — Đồng bộ với Web Keiki):</b>\n"
                "1. Đăng nhập web Keiki → Mở <b>Hồ sơ HKD</b>\n"
                "2. Bấm <b>Kết nối Telegram Bot</b> để lấy mã 8 ký tự (hoặc quét QR)\n"
                "3. Gửi lệnh <code>/link MÃ_CỦA_BẠN</code> vào đây\n\n"
                "<b>Cách 2 (Dùng thử ngay trên Telegram):</b>\n"
                "Gõ <code>/newshop Tên quán của bạn</code> (VD: <code>/newshop Quán Cà Phê Minh Tâm</code>) để mở sổ riêng ngay lập tức."
            ),
        )

    async def _link_with_code(
        self,
        chat_id: str,
        raw_code: str,
        user_name: str,
        username: str,
    ) -> None:
        if settings.enable_rate_limit:
            ok_link, _, retry_sec = rate_limiter.check(f"tg_link:{chat_id}", limit=5, window_seconds=600.0)
            if not ok_link:
                await self.send_message(
                    chat_id,
                    f"⏳ Bạn vừa thử liên kết quá nhiều lần. Vui lòng đợi {retry_sec} giây rồi thử lại nhé.",
                )
                return
        rec = self.repo.consume_telegram_link_code(raw_code)
        if not rec:
            await self.send_message(
                chat_id,
                "❌ Mã liên kết không đúng hoặc đã hết hạn (hiệu lực 10 phút). Vui lòng tạo lại mã mới trên web Keiki nhé.",
            )
            return

        hid = str(rec["household_id"])
        # Remove any old link for this household if re-linking from another Telegram account
        old_link = self.repo.get_telegram_link_by_household(hid)
        if old_link and str(old_link.get("chat_id")) != chat_id:
            self.repo.delete_telegram_link(str(old_link["chat_id"]))

        self.repo.save_telegram_link(
            chat_id,
            {
                "household_id": hid,
                "telegram_username": username,
                "telegram_first_name": user_name,
                "daily_summary_enabled": True,
            },
        )
        hh = self.repo.get_household(hid) or {}
        shop_name = hh.get("name") or "Hộ kinh doanh cá thể"
        owner = hh.get("owner") or rec.get("owner") or user_name
        realtime_hub.publish(
            hid,
            "telegram_link_changed",
            {"source": "telegram", "linked": True, "telegram_username": username, "telegram_first_name": user_name},
        )

        await self.send_message(
            chat_id,
            (
                f"🎉 <b>Liên kết thành công!</b>\n"
                f"🏪 Hộ kinh doanh: <b>{_esc(shop_name)}</b>\n"
                f"👤 Chủ hộ: {_esc(owner)}\n\n"
                "Từ giờ mọi hóa đơn ảnh, ảnh VietQR và tin nhắn thoại gửi vào đây sẽ tự động kiểm toán và đồng bộ trực tiếp với sổ Web Keiki của bạn!"
            ),
            reply_markup=self._main_menu_keyboard(),
        )

    # ------------------------------------------------------------------
    # Multimodal Ingestion (Photo / VietQR / Voice / Quick Text)
    # ------------------------------------------------------------------

    async def _handle_media_upload(
        self,
        chat_id: str,
        hid: str,
        actor: str,
        file_id: str,
        mime_type: str,
        kind: DocumentKind,
        filename: str,
    ) -> None:
        await self.send_chat_action(chat_id, "typing")
        status_note = (
            "🎤 Đang nghe tin nhắn thoại và bóc tách giao dịch..."
            if kind == "audio"
            else "📸 Đang đọc ảnh chứng từ & chạy 6 bước kiểm toán..."
        )
        await self.send_message(chat_id, status_note)

        try:
            downloaded = await self.download_file(file_id)
        except ValueError as exc:
            await self.send_message(chat_id, f"⚠️ {_esc(exc)}")
            return

        if not downloaded:
            await self.send_message(chat_id, "❌ Không tải được tệp từ Telegram. Bạn vui lòng gửi lại nhé.")
            return

        data, _ = downloaded
        is_valid, sec_err = await asyncio.to_thread(validate_file_security, data, mime_type)
        if not is_valid:
            await self.send_message(chat_id, f"⚠️ {_esc(sec_err)}")
            return

        allowed, quota = self.repo.consume_ai_quota(hid, "scan")
        if not allowed:
            await self.send_message(
                chat_id,
                (
                    f"⚠️ Hộ kinh doanh đã dùng hết <b>{quota['ai_scans_used']}/{quota['ai_scans_limit']}</b> "
                    f"lượt AI đọc chứng từ trong tháng {quota['month']}."
                ),
            )
            return

        if mime_type in ("image/jpeg", "image/png", "image/webp"):
            data = await asyncio.to_thread(strip_image_exif, data, mime_type)

        doc_id = f"doc_{uuid.uuid4().hex[:16]}"
        ext = _ALLOWED_TG_MIMES.get(mime_type, ".bin")
        storage_path = f"{hid}/{doc_id}{ext}"
        sha256_hex = hashlib.sha256(data).hexdigest()

        try:
            await asyncio.to_thread(storage_service.save_bytes, storage_path, data, mime_type)
        except ApiError as exc:
            await self.send_message(chat_id, f"❌ {_esc(exc.message)}")
            return
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.repo.save_document(
            DocumentRecord(
                id=doc_id,
                household_id=hid,
                kind=kind,
                mime_type=mime_type,
                sha256=sha256_hex,
                storage_path=storage_path,
                uploaded_at=now_iso,
                preset_hint=None,
            )
        )

        doc_ref = DocumentRef(
            document_id=doc_id,
            kind=kind,
            mime_type=mime_type,
            data=data,
            sha256=sha256_hex,
            filename=re.sub(r"[^a-zA-Z0-9_\-\.]", "_", filename)[:80],
            preset_hint=None,
        )
        await self._process_and_reply_document(chat_id, hid, actor, doc_ref)

    async def _handle_text_transaction(
        self,
        chat_id: str,
        hid: str,
        actor: str,
        raw_text: str,
    ) -> None:
        clean_transcript = sanitize_prompt_input(raw_text, max_len=500)
        if len(clean_transcript) < 3:
            await self.send_message(chat_id, "⚠️ Nội dung giao dịch quá ngắn. Bạn nhập rõ món và số tiền nhé.")
            return

        allowed, quota = self.repo.consume_ai_quota(hid, "scan")
        if not allowed:
            await self.send_message(
                chat_id,
                f"⚠️ Đã hết hạn mức quét AI tháng {quota['month']} ({quota['ai_scans_used']}/{quota['ai_scans_limit']}).",
            )
            return

        await self.send_chat_action(chat_id, "typing")
        doc_id = f"doc_{uuid.uuid4().hex[:16]}"
        storage_path = f"{hid}/{doc_id}.txt"
        data = clean_transcript.encode("utf-8")
        sha256_hex = hashlib.sha256(data + doc_id.encode()).hexdigest()
        hint = f"voice:{clean_transcript}"
        mime_type = "text/plain; charset=utf-8"

        try:
            await asyncio.to_thread(storage_service.save_bytes, storage_path, data, mime_type)
        except ApiError as exc:
            await self.send_message(chat_id, f"❌ {_esc(exc.message)}")
            return
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.repo.save_document(
            DocumentRecord(
                id=doc_id,
                household_id=hid,
                kind="audio",
                mime_type=mime_type,
                sha256=sha256_hex,
                storage_path=storage_path,
                uploaded_at=now_iso,
                preset_hint=hint,
            )
        )

        doc_ref = DocumentRef(
            document_id=doc_id,
            kind="audio",
            mime_type=mime_type,
            data=data,
            sha256=sha256_hex,
            filename="telegram_text.txt",
            preset_hint=hint,
        )
        await self._process_and_reply_document(chat_id, hid, actor, doc_ref)

    async def _process_and_reply_document(
        self,
        chat_id: str,
        hid: str,
        actor: str,
        doc_ref: DocumentRef,
    ) -> Transaction | None:
        ctx = AgentContext(
            household_id=hid,
            repo=self.repo,
            settings=AgentSettings(
                gemini_api_key=settings.gemini_api_key or None,
                gemini_model=settings.gemini_model,
                reference_date=_vn_now().strftime("%Y-%m-%d"),
            ),
        )

        saved_tx: Transaction | None = None
        error_msg: str | None = None

        try:
            async for ev in process_document(doc_ref, ctx):
                if ev.step == "error" or ev.status == "error":
                    error_msg = ev.message
                elif ev.step == "done" and "transaction" in ev.data:
                    tx_dict = dict(ev.data["transaction"])
                    tx_id = f"txn_{uuid.uuid4().hex[:16]}"
                    tx_dict["id"] = tx_id
                    now_iso = tx_dict.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    tx_date = str(tx_dict.get("date") or "")
                    decision = str(ev.data.get("decision") or tx_dict.get("status") or "needs_review")
                    clarification = ev.data.get("clarification_question") or tx_dict.get("clarification_question")

                    if self.repo.is_period_locked(hid, tx_date) and decision == "recorded":
                        decision = "needs_review"
                        tx_dict["status"] = "needs_review"
                        month_label = tx_date[:7] if len(tx_date) >= 7 else tx_date
                        lock_msg = (
                            f"Kỳ sổ tháng {month_label} đang chốt khóa. "
                            "Bút toán được tạm giữ ở mục Cần hỏi lại cho tới khi mở khóa kỳ sổ."
                        )
                        clarification = clarification or lock_msg
                        tx_dict["clarification_question"] = clarification

                    amt_val = int(tx_dict.get("amount_vnd") or 0)
                    tx_dict["audit_log"] = [
                        {
                            "timestamp": now_iso,
                            "action": "created",
                            "actor": actor,
                            "summary": f"Trích xuất tự động qua Telegram Bot ({_fmt_vnd(amt_val)})",
                        }
                    ]
                    saved_tx = Transaction.model_validate(tx_dict)
                    self.repo.save_transaction(saved_tx)
                    realtime_hub.publish(
                        hid,
                        "transaction_created",
                        {
                            "source": "telegram",
                            "transaction_id": saved_tx.id,
                            "counterparty": saved_tx.counterparty or "Giao dịch mới",
                            "amount_vnd": saved_tx.amount_vnd,
                            "tx_type": saved_tx.type,
                            "status": saved_tx.status,
                        },
                    )
        except Exception as exc:
            logger.exception("Telegram process_document failed: %s", exc)
            error_msg = "Lỗi nội bộ khi phân tích chứng từ. Bạn vui lòng thử lại sau nhé."

        if error_msg and not saved_tx:
            await self.send_message(chat_id, f"❌ <b>Không thể xử lý chứng từ:</b>\n{_esc(error_msg)}")
            return None

        if not saved_tx:
            await self.send_message(chat_id, "❌ Không trích xuất được giao dịch từ chứng từ này.")
            return None

        card_text = self._format_transaction_card(saved_tx, include_items=True)
        markup = self._build_transaction_keyboard(saved_tx)
        await self.send_message(chat_id, card_text, reply_markup=markup)

        if saved_tx.status == "recorded" and saved_tx.type == "revenue":
            await self._maybe_send_threshold_alert(chat_id, hid, saved_tx.date[:7])
        return saved_tx

    # ------------------------------------------------------------------
    # AI Copilot Q&A
    # ------------------------------------------------------------------

    async def _handle_copilot_question(
        self,
        chat_id: str,
        hid: str,
        actor: str,
        question: str,
    ) -> None:
        await self.send_chat_action(chat_id, "typing")
        month_match = re.search(r"\b(20\d{2})[-/](0?[1-9]|1[0-2])\b", question)
        if month_match:
            month_str = f"{month_match.group(1)}-{int(month_match.group(2)):02d}"
        else:
            month_str = _vn_now().strftime("%Y-%m")

        try:
            res = await run_agent_chat_for_household(
                hid=hid,
                actor=actor,
                message=question,
                month=month_str,
            )
        except ApiError as exc:
            await self.send_message(chat_id, f"⚠️ {_esc(exc.message)}")
            return
        except Exception as exc:
            logger.warning("Telegram AI Copilot error: %s", exc)
            await self.send_message(chat_id, "❌ Trợ lý AI tạm bận. Bạn thử hỏi lại sau vài giây nhé.")
            return

        reply_lines = [f"🤖 <b>Trợ lý Keiki AI</b>\n\n{_esc(res.reply)}"]
        if res.data_updated:
            realtime_hub.publish(hid, "transaction_updated", {"source": "telegram", "action": "copilot"})
            reply_lines.append("\n✅ <i>Dữ liệu sổ kế toán đã được cập nhật tự động.</i>")
        await self.send_message(chat_id, "\n".join(reply_lines))

    # ------------------------------------------------------------------
    # Callback Query Handlers (Inline Buttons)
    # ------------------------------------------------------------------

    async def _handle_callback_query(self, cq: dict[str, Any]) -> None:
        cq_id = str(cq.get("id") or "")
        data = str(cq.get("data") or "")
        msg = cq.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id") or "")
        message_id = int(msg.get("message_id") or 0)
        user = cq.get("from") or {}
        user_name = " ".join(
            p for p in [str(user.get("first_name") or "").strip(), str(user.get("last_name") or "").strip()] if p
        ) or str(user.get("username") or "Chủ hộ")
        actor = f"Telegram Bot ({user_name})"

        link = self.repo.get_telegram_link_by_chat(chat_id)
        if not link:
            await self.answer_callback_query(cq_id, "Bạn chưa liên kết sổ hộ kinh doanh.", show_alert=True)
            return
        hid = str(link["household_id"])

        # Shortcut menu callbacks
        if data.startswith("cmd:"):
            sub = data.split(":", 1)[1]
            await self.answer_callback_query(cq_id)
            if sub == "today":
                text, markup = self._build_today_summary(hid, _vn_now().strftime("%Y-%m-%d"), is_nightly=False)
                await self.send_message(chat_id, text, reply_markup=markup)
            elif sub == "month":
                text, markup = await self._build_month_report(hid, _vn_now().strftime("%Y-%m"))
                await self.send_message(chat_id, text, reply_markup=markup)
            elif sub == "pending":
                await self._send_pending_list(chat_id, hid)
            elif sub == "export":
                m = _vn_now().strftime("%Y-%m")
                await self._handle_command(chat_id, "/export", m, user_name, str(user.get("username") or ""))
            return

        # Export callbacks
        if data.startswith("exp:"):
            parts = data.split(":", 2)
            if len(parts) == 3:
                fmt, month_str = parts[1], parts[2].strip()
                if fmt not in ("xlsx", "zip") or not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", month_str):
                    await self.answer_callback_query(cq_id, "Tham số kỳ kế toán không hợp lệ.", show_alert=True)
                    return
                await self.answer_callback_query(cq_id, "Đang tạo tệp sổ kế toán...")
                await self._send_export_file(chat_id, hid, fmt, month_str)
            return

        # Daily summary toggle callbacks
        if data in ("sum:on", "sum:off"):
            enabled = data == "sum:on"
            link["daily_summary_enabled"] = enabled
            self.repo.save_telegram_link(chat_id, link)
            await self.answer_callback_query(cq_id, "Đã bật báo cáo 21:00" if enabled else "Đã tắt báo cáo 21:00")
            return

        # Transaction callbacks: tx:<action>:<tx_id>
        if data.startswith("tx:"):
            parts = data.split(":", 2)
            if len(parts) != 3:
                await self.answer_callback_query(cq_id, "Dữ liệu nút không hợp lệ.")
                return
            action, tx_id = parts[1], parts[2]
            tx = self.repo.get_transaction(tx_id)
            if not tx or tx.household_id != hid:
                await self.answer_callback_query(cq_id, "Không tìm thấy bút toán này.", show_alert=True)
                return

            if action == "it":
                await self.answer_callback_query(cq_id)
                await self.send_message(chat_id, self._format_items_detail(tx))
                return

            if action == "tts":
                await self.answer_callback_query(cq_id, "🔊 Đang tạo giọng đọc tiếng Việt...")
                await self._send_tts_voice(chat_id, tx)
                return

            if action == "ed":
                if self.repo.is_period_locked(hid, tx.date):
                    await self.answer_callback_query(
                        cq_id,
                        f"Kỳ sổ tháng {tx.date[:7]} đang bị khóa, không thể sửa.",
                        show_alert=True,
                    )
                    return
                self._prune_pending_edits()
                self._pending_edits[chat_id] = {
                    "tx_id": tx.id,
                    "expires_at": datetime.now(timezone.utc).timestamp() + 300.0,
                }
                await self.answer_callback_query(cq_id, "Nhập số tiền mới vào khung chat")
                await self.send_message(
                    chat_id,
                    (
                        f"✏️ <b>Sửa số tiền cho bút toán</b> <code>{_esc(tx.id)}</code>\n"
                        f"• Đối tác: {_esc(tx.counterparty or 'Giao dịch')}\n"
                        f"• Số tiền hiện tại: <b>{_fmt_vnd(tx.amount_vnd)}</b>\n\n"
                        "👉 Hãy nhắn số tiền đúng (VD: <code>450000</code> hoặc <code>450k</code>), hoặc gõ /cancel để hủy."
                    ),
                )
                return

            if action == "ok":
                if tx.status == "rejected":
                    await self.answer_callback_query(
                        cq_id,
                        "Bút toán này đã bị xóa/hủy, không thể duyệt trực tiếp. Hãy khôi phục từ Thùng rác trên web.",
                        show_alert=True,
                    )
                    return
                if self.repo.is_period_locked(hid, tx.date):
                    await self.answer_callback_query(
                        cq_id,
                        f"Kỳ sổ tháng {tx.date[:7]} đã chốt khóa. Mở khóa trên web trước khi duyệt.",
                        show_alert=True,
                    )
                    return
                if tx.amount_vnd == 1000 and any(
                    w.code == "MISSING_FIELD" and "số tiền" in w.message for w in tx.warnings
                ):
                    await self.answer_callback_query(
                        cq_id,
                        "Chứng từ này chưa rõ số tiền. Vui lòng bấm '✏️ Sửa số tiền' để nhập số tiền thật trước khi duyệt.",
                        show_alert=True,
                    )
                    return
                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                updated = tx.model_copy(
                    update={
                        "status": "recorded",
                        "clarification_question": None,
                        "audit_log": [
                            *tx.audit_log,
                            AuditLogEntry(
                                timestamp=now_iso,
                                action="confirmed",
                                actor=actor,
                                summary="Xác nhận duyệt ghi vào sổ chính qua Telegram Bot",
                            ),
                        ],
                        "updated_at": now_iso,
                    }
                )
                self.repo.save_transaction(updated)
                realtime_hub.publish(
                    hid,
                    "transaction_updated",
                    {
                        "source": "telegram",
                        "action": "confirmed",
                        "transaction_id": updated.id,
                        "counterparty": updated.counterparty or "Giao dịch",
                        "amount_vnd": updated.amount_vnd,
                        "status": updated.status,
                    },
                )
                await self.answer_callback_query(cq_id, "✅ Đã duyệt ghi vào sổ chính!")
                if message_id:
                    await self.edit_message_text(
                        chat_id,
                        message_id,
                        self._format_transaction_card(updated, include_items=True)
                        + "\n\n✅ <b>Đã đóng dấu GHI SỔ thành công!</b>",
                        reply_markup=self._build_transaction_keyboard(updated),
                    )
                if updated.type == "revenue":
                    await self._maybe_send_threshold_alert(chat_id, hid, updated.date[:7])
                return

            if action == "mg":
                if tx.status == "rejected":
                    await self.answer_callback_query(cq_id, "Bút toán đã bị hủy, không thể gộp.", show_alert=True)
                    return
                if not tx.duplicate_of_id:
                    await self.answer_callback_query(cq_id, "Không tìm thấy bút toán gốc để gộp.", show_alert=True)
                    return
                orig_tx = self.repo.get_transaction(tx.duplicate_of_id)
                if orig_tx and orig_tx.status == "rejected":
                    await self.answer_callback_query(
                        cq_id,
                        "Bút toán gốc đã bị hủy, không thể gộp vào.",
                        show_alert=True,
                    )
                    return
                if not orig_tx or orig_tx.household_id != hid:
                    await self.answer_callback_query(cq_id, "Không tìm thấy bút toán gốc hợp lệ.", show_alert=True)
                    return
                if self.repo.is_period_locked(hid, tx.date) or self.repo.is_period_locked(hid, orig_tx.date):
                    await self.answer_callback_query(
                        cq_id,
                        f"Kỳ sổ tháng {orig_tx.date[:7]} đang bị khóa, không thể gộp.",
                        show_alert=True,
                    )
                    return

                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                merged_docs = list(orig_tx.linked_document_ids)
                for did in ([tx.document_id] if tx.document_id else []) + tx.linked_document_ids:
                    if did and did not in merged_docs:
                        merged_docs.append(did)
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
                        "audit_log": [
                            *orig_tx.audit_log,
                            AuditLogEntry(
                                timestamp=now_iso,
                                action="merged",
                                actor=actor,
                                summary=f"Gộp chứng từ trùng chéo {tx.id} qua Telegram Bot ({', '.join(merged_docs)})",
                            ),
                        ],
                        "updated_at": now_iso,
                    }
                )
                self.repo.save_transaction(updated_orig)

                rejected_dup = tx.model_copy(
                    update={
                        "status": "rejected",
                        "clarification_question": None,
                        "audit_log": [
                            *tx.audit_log,
                            AuditLogEntry(
                                timestamp=now_iso,
                                action="merged",
                                actor=actor,
                                summary=f"Đã gộp chứng từ vào bút toán gốc {orig_tx.id} qua Telegram Bot",
                            ),
                        ],
                        "updated_at": now_iso,
                    }
                )
                self.repo.save_transaction(rejected_dup)
                realtime_hub.publish(
                    hid,
                    "transaction_updated",
                    {
                        "source": "telegram",
                        "action": "merged",
                        "transaction_id": updated_orig.id,
                        "counterparty": updated_orig.counterparty or "Giao dịch",
                        "amount_vnd": updated_orig.amount_vnd,
                        "status": updated_orig.status,
                    },
                )

                await self.answer_callback_query(cq_id, "🔗 Đã gộp 2 chứng từ làm một!")
                if message_id:
                    await self.edit_message_text(
                        chat_id,
                        message_id,
                        (
                            f"🔗 <b>Đã gộp chứng từ trùng thành công!</b>\n"
                            f"• Bút toán gốc giữ lại: <code>{_esc(updated_orig.id)}</code>\n"
                            f"• Đối tác: <b>{_esc(updated_orig.counterparty or 'Giao dịch')}</b>\n"
                            f"• Số tiền: <b>{_fmt_vnd(updated_orig.amount_vnd)}</b>\n"
                            f"• Số ảnh đối chiếu đính kèm: <b>{len(merged_docs)} chứng từ</b>\n"
                            f"• Đã tránh ghi trùng 2 lần vào sổ."
                        ),
                    )
                return

            if action == "rj":
                if self.repo.is_period_locked(hid, tx.date):
                    await self.answer_callback_query(
                        cq_id,
                        f"Kỳ sổ tháng {tx.date[:7]} đang bị khóa, không thể hủy.",
                        show_alert=True,
                    )
                    return
                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                rejected = tx.model_copy(
                    update={
                        "status": "rejected",
                        "audit_log": [
                            *tx.audit_log,
                            AuditLogEntry(
                                timestamp=now_iso,
                                action="rejected",
                                actor=actor,
                                summary="Từ chối / Xóa mềm qua Telegram Bot (giữ vết kiểm toán)",
                            ),
                        ],
                        "updated_at": now_iso,
                    }
                )
                self.repo.save_transaction(rejected)
                realtime_hub.publish(
                    hid,
                    "transaction_updated",
                    {
                        "source": "telegram",
                        "action": "rejected",
                        "transaction_id": rejected.id,
                        "counterparty": rejected.counterparty or "Giao dịch",
                        "amount_vnd": rejected.amount_vnd,
                        "status": rejected.status,
                    },
                )
                await self.answer_callback_query(cq_id, "🗑️ Đã bỏ qua / xóa mềm bút toán.")
                if message_id:
                    await self.edit_message_text(
                        chat_id,
                        message_id,
                        (
                            f"🗑️ <b>Đã bỏ qua bút toán</b> <code>{_esc(tx.id)}</code>\n"
                            f"• {_esc(tx.counterparty or 'Giao dịch')} — {_fmt_vnd(tx.amount_vnd)}\n"
                            "<i>(Bút toán được chuyển vào thùng rác và vẫn lưu nhật ký kiểm toán trên web.)</i>"
                        ),
                    )
                return

        await self.answer_callback_query(cq_id)

    async def _complete_edit_amount(
        self,
        chat_id: str,
        hid: str,
        actor: str,
        tx_id: str,
        raw_text: str,
    ) -> None:
        new_amount = _parse_edited_amount_vnd(raw_text)
        if not new_amount:
            await self.send_message(
                chat_id,
                "⚠️ Không nhận diện được số tiền hợp lệ. Hãy nhập lại (VD: <code>450000</code> hoặc <code>450k</code>), hoặc gõ /cancel để hủy.",
            )
            return

        self._pending_edits.pop(chat_id, None)
        tx = self.repo.get_transaction(tx_id)
        if not tx or tx.household_id != hid:
            await self.send_message(chat_id, "❌ Không tìm thấy bút toán cần sửa.")
            return
        if self.repo.is_period_locked(hid, tx.date):
            await self.send_message(chat_id, f"🔒 Kỳ sổ tháng {tx.date[:7]} đang bị khóa, không thể sửa số tiền.")
            return

        old_amount = tx.amount_vnd
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        from agent.schemas import ExtractionResult as _ExtRes
        from agent.tools.validate_totals import validate_totals as _recheck_totals

        rechecked_mismatch = _recheck_totals(_ExtRes(amount_vnd=new_amount, items=tx.items))
        cleaned_warnings = [
            w
            for w in tx.warnings
            if w.code != "TOTAL_MISMATCH"
            and not (w.code == "MISSING_FIELD" and "số tiền" in w.message)
        ]
        if rechecked_mismatch:
            cleaned_warnings.extend(rechecked_mismatch)
        has_blocking_warnings = any(
            w.severity in ("high", "medium")
            and w.code in ("CROSS_DUPLICATE", "DUPLICATE", "PRICE_ANOMALY", "TOTAL_MISMATCH", "MISSING_FIELD")
            for w in cleaned_warnings
        )
        next_status = "needs_review" if has_blocking_warnings else "recorded"
        next_clarification = tx.clarification_question if has_blocking_warnings else None
        updated = tx.model_copy(
            update={
                "amount_vnd": new_amount,
                "status": next_status,
                "clarification_question": next_clarification,
                "warnings": cleaned_warnings,
                "audit_log": [
                    *tx.audit_log,
                    AuditLogEntry(
                        timestamp=now_iso,
                        action="edited",
                        actor=actor,
                        summary=(
                            f"Cập nhật số tiền qua Telegram Bot: {_fmt_vnd(old_amount)} → {_fmt_vnd(new_amount)}"
                            + (" và duyệt ghi sổ" if next_status == "recorded" else " (giữ chờ duyệt do còn cảnh báo)")
                        ),
                    ),
                ],
                "updated_at": now_iso,
            }
        )
        self.repo.save_transaction(updated)
        realtime_hub.publish(
            hid,
            "transaction_updated",
            {
                "source": "telegram",
                "action": "edited",
                "transaction_id": updated.id,
                "counterparty": updated.counterparty or "Giao dịch",
                "amount_vnd": updated.amount_vnd,
                "status": updated.status,
            },
        )
        header_line = (
            "✅ <b>Đã cập nhật số tiền &amp; đóng dấu GHI SỔ!</b>"
            if next_status == "recorded"
            else "⚠️ <b>Đã cập nhật số tiền (giữ ở mục Cần hỏi lại do còn cảnh báo):</b>"
        )
        await self.send_message(
            chat_id,
            (
                f"{header_line}\n"
                f"• Mã bút toán: <code>{_esc(updated.id)}</code>\n"
                f"• Số tiền cũ: <s>{_fmt_vnd(old_amount)}</s>\n"
                f"• Số tiền mới: <b>{_fmt_vnd(new_amount)}</b>"
            ),
            reply_markup=self._build_transaction_keyboard(updated),
        )
        if updated.type == "revenue":
            await self._maybe_send_threshold_alert(chat_id, hid, updated.date[:7])

    # ------------------------------------------------------------------
    # Reports, Exports, TTS & Proactive Threshold Alerts
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_month_arg(arg: str) -> str:
        clean = (arg or "").strip()
        m = re.match(r"^(20\d{2})[-/](0?[1-9]|1[0-2])$", clean)
        if m:
            return f"{m.group(1)}-{int(m.group(2)):02d}"
        return _vn_now().strftime("%Y-%m")

    def _build_today_summary(
        self,
        hid: str,
        today_str: str,
        is_nightly: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        hh = self.repo.get_household(hid) or {}
        shop_name = hh.get("name") or "Hộ kinh doanh"
        today_txs = self.repo.list_transactions(household_id=hid, date_from=today_str, date_to=today_str)
        recorded = [t for t in today_txs if t.status == "recorded"]
        pending_all = self.repo.list_transactions(household_id=hid, status="needs_review")

        rev = sum(t.amount_vnd for t in recorded if t.type == "revenue")
        exp = sum(t.amount_vnd for t in recorded if t.type == "expense")
        net = rev - exp
        net_sign = "+" if net >= 0 else "-"

        title = (
            f"🌙 <b>Tổng kết cuối ngày {_fmt_date_vi(today_str)}</b>"
            if is_nightly
            else f"📅 <b>Tình hình thu chi hôm nay ({_fmt_date_vi(today_str)})</b>"
        )
        lines = [
            title,
            f"🏪 {_esc(shop_name)}\n",
            f"💰 Tổng thu đã ghi sổ: <b>+{_fmt_vnd(rev)}</b>",
            f"💸 Tổng chi đã ghi sổ: <b>-{_fmt_vnd(exp)}</b>",
            f"📈 Chênh lệch Thu − Chi: <b>{net_sign}{_fmt_vnd(abs(net))}</b>",
            f"🧾 Số bút toán hôm nay: <b>{len(recorded)}</b> đã ghi sổ",
        ]
        if pending_all:
            lines.append(
                f"\n⚠️ Hiện còn <b>{len(pending_all)} chứng từ cần hỏi lại</b> chưa duyệt."
            )
        else:
            lines.append("\n✅ Tất cả chứng từ đều đã đối chiếu sạch sẽ!")

        buttons: list[list[dict[str, str]]] = []
        if pending_all:
            buttons.append([{"text": f"🔍 Xem {len(pending_all)} mục chờ duyệt", "callback_data": "cmd:pending"}])
        buttons.append(
            [
                {"text": "📊 Báo cáo tháng", "callback_data": "cmd:month"},
                {"text": "📤 Xuất sổ Excel", "callback_data": "cmd:export"},
            ]
        )
        return "\n".join(lines), {"inline_keyboard": buttons}

    async def _build_month_report(self, hid: str, month_str: str) -> tuple[str, dict[str, Any]]:
        rep = await build_report(
            repo=self.repo,
            household_id=hid,
            period="month",
            anchor=f"{month_str}-12",
            include_ai_summary=False,
        )
        totals = rep.totals
        hh = self.repo.get_household(hid) or {}
        shop_name = hh.get("name") or "Hộ kinh doanh"

        lines = [
            f"📊 <b>Báo cáo Tháng {_esc(month_str)} — {_esc(shop_name)}</b>\n",
            f"💰 Doanh thu: <b>+{_fmt_vnd(totals['revenue_vnd'])}</b>",
            f"💸 Chi phí: <b>-{_fmt_vnd(totals['expense_vnd'])}</b>",
            f"📈 Lãi tạm tính: <b>{_fmt_vnd(totals['profit_vnd'])}</b>",
            f"🏛️ Thuế GTGT & TNCN ước tính: <b>{_fmt_vnd(totals['estimated_tax_vnd'])}</b>",
            f"⏳ Chờ duyệt: <b>{rep.pending_review}</b> khoản",
        ]

        active_groups = [b for b in rep.tax_breakdown if b.revenue_vnd > 0]
        if active_groups:
            lines.append("\n<b>Phân bổ doanh thu theo nhóm thuế TT 152:</b>")
            for b in active_groups:
                lines.append(
                    f"• {_esc(b.label.split('(')[0].strip())}: {_fmt_vnd(b.revenue_vnd)} "
                    f"({b.rate_pct:g}% → {_fmt_vnd(b.tax_vnd)})"
                )

        if rep.price_increases:
            lines.append("\n<b>⚠️ Cảnh báo giá nhập tăng bất thường:</b>")
            for pi in rep.price_increases[:3]:
                sign = "+" if pi.pct >= 0 else ""
                lines.append(
                    f"• {_esc(pi.item)} ({_esc(pi.counterparty)}): "
                    f"{_fmt_vnd(pi.old_vnd)} → <b>{_fmt_vnd(pi.new_vnd)}</b> ({sign}{pi.pct:g}%)"
                )

        if rep.tax_threshold:
            lines.append(
                f"\n📌 <b>Ngưỡng doanh thu quy đổi năm:</b> {_fmt_vnd(rep.tax_threshold.annualized_revenue_vnd)}\n"
                f"<i>{_esc(rep.tax_threshold.status_label)}</i>"
            )

        lines.append(
            f"\n🏦 <b>Hồ sơ vay vốn ngân hàng:</b> {rep.loan_readiness.verified_ratio_pct}% có chứng từ gốc "
            f"({rep.loan_readiness.cross_verified_count} giao dịch đối chiếu kép Hóa đơn + VietQR)."
        )

        markup = {
            "inline_keyboard": [
                [
                    {"text": f"📊 Tải Excel {month_str}", "callback_data": f"exp:xlsx:{month_str}"},
                    {"text": f"📦 Tải ZIP {month_str}", "callback_data": f"exp:zip:{month_str}"},
                ]
            ]
        }
        return "\n".join(lines), markup

    async def _send_pending_list(self, chat_id: str, hid: str) -> None:
        pending = self.repo.list_transactions(household_id=hid, status="needs_review")
        if not pending:
            await self.send_message(chat_id, "✅ Tuyệt vời! Hiện không có chứng từ nào đang chờ xác nhận.")
            return

        await self.send_message(
            chat_id,
            f"🔍 <b>Có {len(pending)} bút toán đang chờ bạn xác nhận</b> (hiển thị tối đa 5 mục mới nhất):",
        )
        for tx in pending[:5]:
            await self.send_message(
                chat_id,
                self._format_transaction_card(tx, include_items=True),
                reply_markup=self._build_transaction_keyboard(tx),
            )

    async def _send_export_file(self, chat_id: str, hid: str, fmt: str, month_str: str) -> None:
        if fmt not in ("xlsx", "zip") or not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", (month_str or "").strip()):
            await self.send_message(chat_id, "❌ Kỳ kế toán không hợp lệ (định dạng chuẩn YYYY-MM).")
            return
        month_str = month_str.strip()
        await self.send_chat_action(chat_id, "upload_document")
        try:
            if fmt == "zip":
                zip_bytes = await asyncio.to_thread(
                    generate_export_zip,
                    repo=self.repo,
                    month=month_str,
                    household_id=hid,
                )
                await self.send_document(
                    chat_id,
                    filename=f"Keiki_SoKeToan_KemChungTu_{month_str}.zip",
                    content=zip_bytes,
                    mime_type="application/zip",
                    caption=(
                        f"📦 <b>Trọn gói Sổ TT 152 + Ảnh chứng từ gốc tháng {_esc(month_str)}</b>\n"
                        "Sẵn sàng nộp thuế hoặc gửi ngân hàng thẩm định vay vốn."
                    ),
                )
            else:
                xlsx_bytes = await asyncio.to_thread(
                    generate_tt152_excel,
                    repo=self.repo,
                    month=month_str,
                    household_id=hid,
                )
                await self.send_document(
                    chat_id,
                    filename=f"Keiki_SoKeToan_{month_str}.xlsx",
                    content=xlsx_bytes,
                    mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    caption=(
                        f"📊 <b>Sổ kế toán chuẩn TT 152/2025/TT-BTC tháng {_esc(month_str)}</b>\n"
                        "Gồm 5 sheets: S2a-HKD, S2c-HKD, S2d-HKD, S2e-HKD và Hồ sơ vay vốn ngân hàng."
                    ),
                )
        except Exception as exc:
            logger.exception("Telegram export error: %s", exc)
            await self.send_message(chat_id, "❌ Không thể xuất tệp sổ kế toán lúc này. Bạn thử lại sau nhé.")

    async def _send_tts_voice(self, chat_id: str, tx: Transaction) -> None:
        text_to_speak = tx.clarification_question or (
            f"Giao dịch {tx.counterparty or 'hộ kinh doanh'} ngày {_fmt_date_vi(tx.date)}, "
            f"số tiền {tx.amount_vnd} đồng. Anh chị vui lòng kiểm tra và xác nhận giúp Keiki nhé."
        )
        await self.send_chat_action(chat_id, "record_voice")
        try:
            audio_bytes, _provider, _hit = await synthesize_vietnamese_tts_bytes(text_to_speak)
        except Exception as exc:
            logger.warning("Telegram TTS error: %s", exc)
            audio_bytes = b""

        if not audio_bytes:
            await self.send_message(
                chat_id,
                f"🔊 <i>(Giọng đọc tạm chưa sẵn sàng — nội dung câu hỏi:)</i>\n{_esc(text_to_speak)}",
            )
            return

        await self.send_audio(
            chat_id,
            filename=f"keiki_hoi_{tx.id}.mp3",
            content=audio_bytes,
            title=f"Keiki hỏi về {tx.counterparty or tx.id}",
            caption=f"🔊 {_esc(text_to_speak)}",
        )

    async def _maybe_send_threshold_alert(self, chat_id: str, hid: str, month_str: str) -> None:
        link = self.repo.get_telegram_link_by_chat(chat_id)
        if not link:
            return
        try:
            rep = await build_report(
                repo=self.repo,
                household_id=hid,
                period="month",
                anchor=f"{month_str}-12",
                include_ai_summary=False,
            )
        except Exception:
            return
        th = rep.tax_threshold
        if not th:
            return
        ann = th.annualized_revenue_vnd
        alert_code = ""
        alert_text = ""
        if ann > 3_000_000_000:
            alert_code = f"{month_str[:4]}:3b"
            alert_text = (
                f"🚨 <b>Cảnh báo ngưỡng doanh thu 3 tỷ/năm!</b>\n"
                f"Doanh thu quy đổi năm hiện ước đạt <b>{_fmt_vnd(ann)}</b>.\n"
                "Theo TT 152/2025/TT-BTC, hộ kinh doanh trên 3 tỷ/năm cần kê khai thuế TNCN theo lợi nhuận ròng (S2b/S2c/S2d/S2e/S3a-HKD)."
            )
        elif ann >= 1_000_000_000:
            alert_code = f"{month_str[:4]}:1b"
            alert_text = (
                f"⚠️ <b>Lưu ý ngưỡng doanh thu 1 tỷ/năm!</b>\n"
                f"Doanh thu quy đổi năm hiện ước đạt <b>{_fmt_vnd(ann)}</b>.\n"
                "Bạn lưu ý quy định về Hóa đơn điện tử khởi tạo từ máy tính tiền và mở đủ bộ sổ S2a–S2e."
            )
        elif ann >= 450_000_000:
            alert_code = f"{month_str[:4]}:500m"
            alert_text = (
                f"📌 <b>Lưu ý mốc miễn thuế 500 triệu/năm!</b>\n"
                f"Doanh thu quy đổi năm hiện ước đạt <b>{_fmt_vnd(ann)}</b> (đã tiệm cận hoặc vượt mốc 500 triệu/năm).\n"
                "Keiki đã tự động ước tính thuế GTGT & TNCN theo từng nhóm ngành trong /month để bạn chủ động dòng tiền."
            )

        if alert_code and link.get("last_threshold_notified") != alert_code:
            link["last_threshold_notified"] = alert_code
            self.repo.save_telegram_link(chat_id, link)
            await self.send_message(chat_id, alert_text)

    # ------------------------------------------------------------------
    # Message & Keyboard Formatting Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _main_menu_keyboard() -> dict[str, Any]:
        return {
            "inline_keyboard": [
                [
                    {"text": "📅 Hôm nay", "callback_data": "cmd:today"},
                    {"text": "📊 Báo cáo tháng", "callback_data": "cmd:month"},
                ],
                [
                    {"text": "🔍 Mục chờ duyệt", "callback_data": "cmd:pending"},
                    {"text": "📤 Xuất sổ TT 152", "callback_data": "cmd:export"},
                ],
            ]
        }

    def _format_transaction_card(self, tx: Transaction, include_items: bool = True) -> str:
        is_rev = tx.type == "revenue"
        sign = "+" if is_rev else "-"
        type_icon = "🟢 Khoản Thu" if is_rev else "🔴 Khoản Chi"
        pay_label = {
            "cash": "Tiền mặt",
            "transfer": "Chuyển khoản / VietQR",
            "unknown": "Chưa rõ thanh toán",
        }.get(tx.payment_method, tx.payment_method)
        status_badge = "✅ <b>ĐÃ GHI SỔ</b>" if tx.status == "recorded" else "⚠️ <b>CẦN HỎI LẠI</b>"
        tax_label = _TAX_GROUP_LABELS.get(tx.tax_group, tx.tax_group)

        lines = [
            f"{status_badge}  |  {type_icon}",
            f"🏪 <b>{_esc(tx.counterparty or 'Giao dịch hộ kinh doanh')}</b>",
            f"💵 Số tiền: <b>{sign}{_fmt_vnd(tx.amount_vnd)}</b>",
            f"📅 Ngày: {_fmt_date_vi(tx.date)} • 💳 {pay_label}",
            f"🏷️ Phân loại: {_esc(tax_label)}",
            f"🔖 Mã: <code>{_esc(tx.id)}</code>",
        ]

        if tx.transcript:
            lines.append(f"🎤 Nội dung: <i>\"{_esc(tx.transcript)}\"</i>")

        if include_items and tx.items:
            lines.append("\n<b>📋 Chi tiết hóa đơn:</b>")
            for idx, it in enumerate(tx.items[:8], start=1):
                qty_str = f"{it.quantity:g}"
                lines.append(
                    f"  {idx}. {_esc(it.name)} — SL: {qty_str} × {_fmt_vnd(it.unit_price_vnd)} = <b>{_fmt_vnd(it.line_total_vnd)}</b>"
                )
            if len(tx.items) > 8:
                lines.append(f"  <i>...và {len(tx.items) - 8} mục khác (bấm Chi tiết món để xem hết)</i>")

        if tx.warnings:
            lines.append("\n<b>🚨 Cảnh báo kiểm toán:</b>")
            for w in tx.warnings:
                lines.append(f"• [{_esc(w.code)}] {_esc(w.message)}")

        if tx.clarification_question:
            lines.append(f"\n💬 <b>Keiki hỏi:</b> {_esc(tx.clarification_question)}")

        return "\n".join(lines)

    def _format_items_detail(self, tx: Transaction) -> str:
        lines = [
            f"🧾 <b>Chi tiết hóa đơn #{_esc(tx.id)}</b>",
            f"🏪 {_esc(tx.counterparty or 'Giao dịch')} • 📅 {_fmt_date_vi(tx.date)}\n",
        ]
        if not tx.items:
            lines.append("<i>Chưa có danh sách mặt hàng chi tiết cho giao dịch này.</i>")
        else:
            total_items = 0
            for idx, it in enumerate(tx.items, start=1):
                qty_str = f"{it.quantity:g}"
                total_items += it.line_total_vnd
                lines.append(
                    f"{idx}. <b>{_esc(it.name)}</b>\n"
                    f"   SL: {qty_str} × {_fmt_vnd(it.unit_price_vnd)} = <b>{_fmt_vnd(it.line_total_vnd)}</b>"
                )
            lines.append(f"\n🧮 Tổng các mục: <b>{_fmt_vnd(total_items)}</b>")
        lines.append(f"💵 Tổng ghi sổ: <b>{_fmt_vnd(tx.amount_vnd)}</b>")
        return "\n".join(lines)

    @staticmethod
    def _build_transaction_keyboard(tx: Transaction) -> dict[str, Any]:
        rows: list[list[dict[str, str]]] = []
        if tx.status == "needs_review":
            primary_row = [{"text": "✅ Đúng rồi, ghi sổ", "callback_data": f"tx:ok:{tx.id}"}]
            if tx.duplicate_of_id:
                primary_row.append({"text": "🔗 Gộp với bill cũ", "callback_data": f"tx:mg:{tx.id}"})
            rows.append(primary_row)
            rows.append(
                [
                    {"text": "✏️ Sửa số tiền", "callback_data": f"tx:ed:{tx.id}"},
                    {"text": "🔊 Nghe Keiki hỏi", "callback_data": f"tx:tts:{tx.id}"},
                ]
            )
            action_row = [{"text": "❌ Bỏ qua chứng từ", "callback_data": f"tx:rj:{tx.id}"}]
            if tx.items:
                action_row.insert(0, {"text": "📋 Chi tiết món", "callback_data": f"tx:it:{tx.id}"})
            rows.append(action_row)
        elif tx.status == "recorded":
            row: list[dict[str, str]] = []
            if tx.items:
                row.append({"text": "📋 Chi tiết món", "callback_data": f"tx:it:{tx.id}"})
            row.append({"text": "✏️ Sửa số tiền", "callback_data": f"tx:ed:{tx.id}"})
            row.append({"text": "🗑️ Xóa mềm", "callback_data": f"tx:rj:{tx.id}"})
            rows.append(row)
        return {"inline_keyboard": rows}


telegram_bot_service = TelegramBotService(default_repo)
