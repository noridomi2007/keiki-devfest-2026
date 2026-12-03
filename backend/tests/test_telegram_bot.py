from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from agent.schemas import AuditLogEntry, Item, Transaction, Warning
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.models import DocumentRecord
from backend.app.repositories.memory import repo
from backend.app.services.storage import storage_service
from backend.app.services.telegram_bot import TelegramBotService, VN_TZ


class RecordingTelegramBot(TelegramBotService):
    """Test double capturing outbound Telegram messages, edits, documents, and audio without network calls."""

    def __init__(self) -> None:
        super().__init__(repository=repo)
        self.sent_messages: list[dict[str, Any]] = []
        self.edited_messages: list[dict[str, Any]] = []
        self.sent_documents: list[dict[str, Any]] = []
        self.sent_audios: list[dict[str, Any]] = []
        self.callback_answers: list[dict[str, Any]] = []
        self.fake_files: dict[str, tuple[bytes, str]] = {}

    async def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML"):
        rec = {"chat_id": str(chat_id), "text": text, "reply_markup": reply_markup}
        self.sent_messages.append(rec)
        return {"ok": True, "result": {"message_id": len(self.sent_messages)}}

    async def edit_message_text(self, chat_id, message_id, text, reply_markup=None):
        rec = {"chat_id": str(chat_id), "message_id": message_id, "text": text, "reply_markup": reply_markup}
        self.edited_messages.append(rec)
        return {"ok": True}

    async def answer_callback_query(self, callback_query_id, text="", show_alert=False):
        self.callback_answers.append({"id": callback_query_id, "text": text, "show_alert": show_alert})
        return {"ok": True}

    async def send_chat_action(self, chat_id, action="typing"):
        return None

    async def send_document(self, chat_id, filename, content, mime_type, caption=""):
        self.sent_documents.append(
            {"chat_id": str(chat_id), "filename": filename, "size": len(content), "mime_type": mime_type}
        )
        return {"ok": True}

    async def send_audio(self, chat_id, filename, content, title="", caption=""):
        self.sent_audios.append({"chat_id": str(chat_id), "filename": filename, "size": len(content)})
        return {"ok": True}

    async def download_file(self, file_id: str):
        return self.fake_files.get(file_id)


def _msg_update(chat_id: int, text: str, username: str = "chuhokd", first_name: str = "Tâm") -> dict[str, Any]:
    return {
        "update_id": 1,
        "message": {
            "message_id": 10,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": chat_id, "first_name": first_name, "username": username},
            "text": text,
        },
    }


def _cb_update(chat_id: int, data: str, message_id: int = 10, first_name: str = "Tâm") -> dict[str, Any]:
    return {
        "update_id": 2,
        "callback_query": {
            "id": "cq_1",
            "from": {"id": chat_id, "first_name": first_name, "username": "chuhokd"},
            "message": {"message_id": message_id, "chat": {"id": chat_id, "type": "private"}},
            "data": data,
        },
    }


def _seed_pair_for_household(hid: str) -> None:
    sample_jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF_TEST_TG"
    for did in ("doc_tg1", "doc_tg2"):
        sp = f"{hid}/{did}.jpg"
        storage_service.save_bytes(sp, sample_jpg, "image/jpeg")
        repo.save_document(
            DocumentRecord(
                id=did,
                household_id=hid,
                kind="image" if did == "doc_tg1" else "transfer",
                mime_type="image/jpeg",
                sha256=f"sha_{did}",
                storage_path=sp,
                uploaded_at="2026-12-03T01:00:00Z",
                preset_hint=None,
            )
        )

    repo.save_transaction(
        Transaction(
            id="txn_tg_orig",
            household_id=hid,
            document_id="doc_tg1",
            linked_document_ids=["doc_tg1"],
            date="2026-12-03",
            type="expense",
            category="nhap_hang",
            tax_group="khong_tinh_thue",
            payment_method="cash",
            amount_vnd=900000,
            counterparty="Đại lý Cà phê Minh Phát",
            items=[Item(name="Cà phê hạt rang xay", quantity=5, unit_price_vnd=180000, line_total_vnd=900000)],
            status="recorded",
            audit_log=[
                AuditLogEntry(
                    timestamp="2026-12-03T01:00:00Z",
                    action="created",
                    actor="Keiki AI Agent",
                    summary="Ghi sổ gốc",
                )
            ],
            source="agent",
            created_at="2026-12-03T01:00:00Z",
            updated_at="2026-12-03T01:00:00Z",
        )
    )
    repo.save_transaction(
        Transaction(
            id="txn_tg_dup",
            household_id=hid,
            document_id="doc_tg2",
            linked_document_ids=["doc_tg2"],
            duplicate_of_id="txn_tg_orig",
            date="2026-12-03",
            type="expense",
            category="nhap_hang",
            tax_group="khong_tinh_thue",
            payment_method="transfer",
            amount_vnd=900000,
            counterparty="Đại lý Cà phê Minh Phát",
            status="needs_review",
            clarification_question="Ảnh chuyển khoản 900.000 đ trùng với hóa đơn giấy trước đó, có gộp lại không?",
            warnings=[
                Warning(
                    code="CROSS_DUPLICATE",
                    severity="high",
                    message="Phát hiện trùng chéo với #txn_tg_orig.",
                )
            ],
            audit_log=[],
            source="agent",
            created_at="2026-12-03T01:05:00Z",
            updated_at="2026-12-03T01:05:00Z",
        )
    )
    repo.save_transaction(
        Transaction(
            id="txn_tg_rev",
            household_id=hid,
            document_id=None,
            linked_document_ids=[],
            date="2026-12-03",
            type="revenue",
            category="an_uong",
            tax_group="san_xuat_van_tai_an_uong",
            payment_method="cash",
            amount_vnd=1500000,
            counterparty="Bán hàng tại quán",
            items=[Item(name="Mì Quảng đặc biệt", quantity=30, unit_price_vnd=50000, line_total_vnd=1500000)],
            status="needs_review",
            clarification_question="Vui lòng xác nhận doanh thu 1.500.000 đ.",
            warnings=[],
            audit_log=[],
            source="agent",
            created_at="2026-12-03T02:00:00Z",
            updated_at="2026-12-03T02:00:00Z",
        )
    )


@pytest.mark.asyncio
async def test_telegram_link_flow_commands_callbacks_and_exports(monkeypatch, tmp_path):
    orig_db = repo._db_file
    orig_state = repo._state_file
    orig_init = repo._sqlite_initialized_path
    repo._db_file = tmp_path / "test_tg.db"
    repo._state_file = tmp_path / "test_tg.json"
    repo._sqlite_initialized_path = None
    repo.reset_to_seed()
    orig_token = settings.telegram_bot_token
    orig_gemini = settings.gemini_api_key
    settings.telegram_bot_token = "123456:TEST_TOKEN"
    settings.gemini_api_key = ""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Register web household & request Telegram link code
            r_reg = await client.post(
                "/api/auth/register",
                json={
                    "phone": "0908887766",
                    "password": "TelegramPassword!123",
                    "owner": "Nguyễn Minh Tâm",
                    "name": "Quán Cà Phê Minh Tâm",
                },
            )
            assert r_reg.status_code == 200
            hid = r_reg.json()["household"]["id"]
            _seed_pair_for_household(hid)

            r_code = await client.post("/api/telegram/link-code")
            assert r_code.status_code == 200
            code = r_code.json()["code"]
            assert len(code) == 8

            bot = RecordingTelegramBot()

            # 2. Unlinked chat gets prompted before linking
            await bot.handle_update(_msg_update(777001, "/today"))
            assert "liên kết" in bot.sent_messages[-1]["text"].lower()

            # 3. Link via /start <code> deep link
            await bot.handle_update(_msg_update(777001, f"/start {code}"))
            assert "Liên kết thành công" in bot.sent_messages[-1]["text"]

            r_status = await client.get("/api/telegram/status")
            assert r_status.status_code == 200
            assert r_status.json()["linked"] is True
            assert r_status.json()["telegram_username"] == "chuhokd"

            # 4. /pending lists pending items with buttons
            bot.sent_messages.clear()
            await bot.handle_update(_msg_update(777001, "/pending"))
            assert len(bot.sent_messages) >= 3
            assert any("txn_tg_dup" in m["text"] for m in bot.sent_messages)

            # 5. Merge CROSS_DUPLICATE via inline button
            await bot.handle_update(_cb_update(777001, "tx:mg:txn_tg_dup"))
            merged_orig = repo.get_transaction("txn_tg_orig")
            assert merged_orig is not None
            assert set(merged_orig.linked_document_ids) >= {"doc_tg1", "doc_tg2"}
            assert merged_orig.payment_method == "transfer"
            assert repo.get_transaction("txn_tg_dup").status == "rejected"
            assert "Telegram Bot" in merged_orig.audit_log[-1].actor

            # 6. Edit amount interactively via tx:ed callback + message reply
            await bot.handle_update(_cb_update(777001, "tx:ed:txn_tg_rev"))
            await bot.handle_update(_msg_update(777001, "1.650.000"))
            rev_tx = repo.get_transaction("txn_tg_rev")
            assert rev_tx is not None
            assert rev_tx.amount_vnd == 1650000
            assert rev_tx.status == "recorded"

            # 7. Show itemized breakdown via tx:it callback
            bot.sent_messages.clear()
            await bot.handle_update(_cb_update(777001, "tx:it:txn_tg_orig"))
            assert "Cà phê hạt rang xay" in bot.sent_messages[-1]["text"]
            assert "180.000 đ" in bot.sent_messages[-1]["text"]

            # 8. /today & /month & /ask Copilot
            bot.sent_messages.clear()
            await bot.handle_update(_msg_update(777001, "/month 2026-12"))
            assert "1.650.000 đ" in bot.sent_messages[-1]["text"]
            assert "900.000 đ" in bot.sent_messages[-1]["text"]

            bot.sent_messages.clear()
            await bot.handle_update(_msg_update(777001, "/ask Tháng 2026-12 tình hình thu chi ra sao?"))
            assert "1.650.000 đ" in bot.sent_messages[-1]["text"]

            # 9. Quick text transaction via /ghi
            bot.sent_messages.clear()
            await bot.handle_update(_msg_update(777001, "/ghi Hôm nay bán 10 tô mì Quảng tiền mặt 400 nghìn"))
            assert any("400.000 đ" in m["text"] for m in bot.sent_messages)

            # 10. Export Excel & ZIP via callbacks
            await bot.handle_update(_cb_update(777001, "exp:xlsx:2026-12"))
            await bot.handle_update(_cb_update(777001, "exp:zip:2026-12"))
            assert len(bot.sent_documents) == 2
            assert bot.sent_documents[0]["filename"].endswith(".xlsx")
            assert bot.sent_documents[1]["filename"].endswith(".zip")
            assert bot.sent_documents[0]["size"] > 2000

            # 11. Daily summary scheduler fires once at 21:00 VN
            bot.sent_messages.clear()
            sent = await bot.run_daily_summaries_if_due(now_vn=datetime(2026, 12, 3, 21, 5, tzinfo=VN_TZ))
            assert sent == 1
            assert "Tổng kết cuối ngày" in bot.sent_messages[-1]["text"]
            # Second run same day does not duplicate
            sent_again = await bot.run_daily_summaries_if_due(now_vn=datetime(2026, 12, 3, 21, 30, tzinfo=VN_TZ))
            assert sent_again == 0

            # 12. Unlink via API
            r_unlink = await client.post("/api/telegram/unlink")
            assert r_unlink.status_code == 200
            assert r_unlink.json()["unlinked"] is True
    finally:
        settings.telegram_bot_token = orig_token
        settings.gemini_api_key = orig_gemini
        repo.reset_to_seed()
        repo._db_file = orig_db
        repo._state_file = orig_state
        repo._sqlite_initialized_path = orig_init


@pytest.mark.asyncio
async def test_telegram_newshop_isolation(tmp_path):
    orig_db = repo._db_file
    orig_state = repo._state_file
    orig_init = repo._sqlite_initialized_path
    repo._db_file = tmp_path / "test_tg_iso.db"
    repo._state_file = tmp_path / "test_tg_iso.json"
    repo._sqlite_initialized_path = None
    repo.reset_to_seed()
    try:
        bot = RecordingTelegramBot()
        await bot.handle_update(_msg_update(1001, "/newshop Quán Phở A"))
        await bot.handle_update(_msg_update(2002, "/newshop Tiệm Trà B"))

        link_a = repo.get_telegram_link_by_chat("1001")
        link_b = repo.get_telegram_link_by_chat("2002")
        assert link_a is not None and link_b is not None
        assert link_a["household_id"] != link_b["household_id"]
        assert repo.get_household(link_a["household_id"])["name"] == "Quán Phở A"
        assert repo.get_household(link_b["household_id"])["name"] == "Tiệm Trà B"
    finally:
        repo.reset_to_seed()
        repo._db_file = orig_db
        repo._state_file = orig_state
        repo._sqlite_initialized_path = orig_init
