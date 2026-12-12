from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import io
import zipfile
import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook

from agent.schemas import Item, Transaction, Warning
from backend.app.core.config import vn_month_iso, vn_now, vn_today_iso
from backend.app.main import app
from backend.app.models import DocumentRecord
from backend.app.repositories.memory import MemoryRepo, repo
from backend.app.services.exporter import generate_export_zip, generate_tt152_excel
from backend.app.services.realtime import HouseholdEventHub
from backend.app.services.report import build_report
from backend.app.services.storage import storage_service


async def _register_and_get_hid(client: AsyncClient, phone: str, shop_name: str = "Tạp hóa Test") -> str:
    r = await client.post(
        "/api/auth/register",
        json={
            "phone": phone,
            "password": "StrongPassword!123",
            "owner": "Chủ Hộ Test",
            "name": shop_name,
        },
    )
    assert r.status_code == 200
    return str(r.json()["household"]["id"])


# =============================================================================
# 1. SSE HouseholdEventHub & Zombie Eviction + Live Web/Telegram Publishing
# =============================================================================
@pytest.mark.asyncio
async def test_realtime_hub_tenant_isolation_and_zombie_eviction():
    hub = HouseholdEventHub()
    received_a: list[str] = []
    received_b: list[str] = []

    async def _collect(hid: str, out: list[str]):
        async for chunk in hub.stream(hid):
            out.append(chunk)
            if len(out) >= 2:
                break

    task_a = asyncio.create_task(_collect("hh_a", received_a))
    task_b = asyncio.create_task(_collect("hh_b", received_b))
    await asyncio.sleep(0.02)

    assert hub.publish("hh_a", "transaction_created", {"amount_vnd": 50_000}) == 1
    await task_a
    assert any('"transaction_created"' in chunk for chunk in received_a)
    # Tenant B must never receive tenant A's event
    task_b.cancel()
    await task_b
    assert all('"transaction_created"' not in chunk for chunk in received_b)

    # Opening (MAX_CLIENTS_PER_HOUSEHOLD + 1) streams must cleanly terminate the oldest stream
    zombie_closed = asyncio.Event()

    async def _oldest_stream():
        async for _chunk in hub.stream("hh_evict"):
            pass
        zombie_closed.set()

    oldest_task = asyncio.create_task(_oldest_stream())
    await asyncio.sleep(0.02)

    extra_iters = [hub.stream("hh_evict") for _ in range(hub.MAX_CLIENTS_PER_HOUSEHOLD)]
    extra_tasks = [asyncio.create_task(it.__anext__()) for it in extra_iters]
    await asyncio.gather(*extra_tasks)
    await asyncio.wait_for(zombie_closed.wait(), timeout=1.0)
    await oldest_task
    for it in extra_iters:
        await it.aclose()


@pytest.mark.asyncio
async def test_transactions_and_telegram_unlink_publish_realtime_events(monkeypatch):
    from backend.app.services.realtime import realtime_hub

    repo.reset_to_seed()
    published: list[tuple[str, str, dict]] = []
    orig_pub = realtime_hub.publish

    def _spy(hid: str, ev_type: str, data=None):
        published.append((hid, ev_type, dict(data or {})))
        return orig_pub(hid, ev_type, data)

    monkeypatch.setattr(realtime_hub, "publish", _spy)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        hid = await _register_and_get_hid(client, "0905111222")

        r_create = await client.post(
            "/api/transactions",
            json={
                "date": "2026-12-09",
                "type": "revenue",
                "tax_group": "phan_phoi_hang_hoa",
                "payment_method": "cash",
                "amount_vnd": 250_000,
                "counterparty": "Khách mua gạo",
            },
        )
        assert r_create.status_code == 201
        tx_id = r_create.json()["id"]

        r_patch = await client.patch(f"/api/transactions/{tx_id}", json={"amount_vnd": 300_000})
        assert r_patch.status_code == 200

        r_del = await client.delete(f"/api/transactions/{tx_id}")
        assert r_del.status_code == 204

        r_res = await client.post(f"/api/transactions/{tx_id}/restore")
        assert r_res.status_code == 200

        repo.save_telegram_link("999001", {"chat_id": "999001", "household_id": hid})
        r_unlink = await client.post("/api/telegram/unlink")
        assert r_unlink.status_code == 200

    types_seen = [ev_t for _, ev_t, _ in published]
    assert "transaction_created" in types_seen
    assert "transaction_updated" in types_seen
    assert "telegram_link_changed" in types_seen


# =============================================================================
# 2. UTC+7 Timezone, Token Price History & Stale TOTAL_MISMATCH Clearing
# =============================================================================
def test_vietnam_timezone_helpers():
    now_vn = vn_now()
    assert now_vn.utcoffset() is not None
    assert now_vn.utcoffset().total_seconds() == 7 * 3600
    assert vn_today_iso() == now_vn.strftime("%Y-%m-%d")
    assert vn_month_iso() == now_vn.strftime("%Y-%m")


@pytest.mark.asyncio
async def test_price_history_token_matching_prevents_false_positive():
    mem = MemoryRepo(persist=False)
    mem.save_transaction(
        Transaction(
            id="tx_beans",
            household_id="hh_coffee",
            date="2026-12-01",
            type="expense",
            category="nhap_hang",
            tax_group="khong_tinh_thue",
            amount_vnd=180_000,
            counterparty="Minh Phát",
            items=[Item(name="Cà phê hạt 1kg", unit="kg", quantity=1, unit_price_vnd=180_000, line_total_vnd=180_000)],
            status="recorded",
            created_at="2026-12-01T08:00:00Z",
            updated_at="2026-12-01T08:00:00Z",
        )
    )
    # "Cà phê" (2 tokens) vs "Cà phê hạt 1kg" (4 tokens -> ratio 0.5 < 0.6) must NOT match
    pts_cup = await mem.price_history("hh_coffee", "ca phe", limit=10)
    assert all("hat 1kg" not in p.item_norm for p in pts_cup)

    # Exact item name or close match still matches
    pts_exact = await mem.price_history("hh_coffee", "ca phe hat 1kg", limit=10)
    assert any(p.unit_price_vnd == 180_000 for p in pts_exact)


@pytest.mark.asyncio
async def test_patch_clears_stale_total_mismatch_when_fixed():
    repo.reset_to_seed()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        hid = await _register_and_get_hid(client, "0905222333")
        tx = Transaction(
            id="tx_mismatch_1",
            household_id=hid,
            date="2026-12-09",
            type="expense",
            category="nhap_hang",
            tax_group="khong_tinh_thue",
            amount_vnd=500_000,
            counterparty="Đại lý A",
            items=[Item(name="Đường", unit="kg", quantity=10, unit_price_vnd=25_000, line_total_vnd=250_000)],
            status="needs_review",
            clarification_question="Lệch tổng tiền 250.000 đ",
            warnings=[Warning(code="TOTAL_MISMATCH", severity="high", message="Lệch tổng")],
            created_at="2026-12-09T09:00:00Z",
            updated_at="2026-12-09T09:00:00Z",
        )
        repo.save_transaction(tx)

        r_fix = await client.patch("/api/transactions/tx_mismatch_1", json={"amount_vnd": 250_000})
        assert r_fix.status_code == 200
        body = r_fix.json()
        assert body["warnings"] == []
        assert body["clarification_question"] is None


# =============================================================================
# 3. Cloud Run Firestore Sync, Backup/Restore JSON, ZIP Safety & Multi-Turn Copilot
# =============================================================================
def test_firestore_list_telegram_links_and_locks_hydration():
    class _FakeSnap:
        def __init__(self, doc_id: str, data: dict):
            self.id = doc_id
            self._data = data
            self.exists = True

        def to_dict(self):
            return dict(self._data)

    class _FakeCol:
        def __init__(self, store: dict):
            self.store = store

        def document(self, doc_id: str):
            col_store = self.store

            class _DocRef:
                def set(self, payload):
                    col_store[doc_id] = dict(payload)

                def get(self):
                    return _FakeSnap(doc_id, col_store[doc_id]) if doc_id in col_store else _FakeSnap(doc_id, {})

                def delete(self):
                    col_store.pop(doc_id, None)

            return _DocRef()

        def where(self, *args, **kwargs):
            flt = kwargs.get("filter")
            field = flt.field_path if flt else args[0]
            val = flt.value if flt else args[2]
            col_store = self.store

            class _Q:
                def stream(self):
                    return [_FakeSnap(k, v) for k, v in col_store.items() if v.get(field) == val]

            return _Q()

        def stream(self):
            return [_FakeSnap(k, v) for k, v in self.store.items()]

    class _FakeFS:
        def __init__(self):
            self.cols: dict[str, dict] = {}

        def batch(self):
            return self

        def collection(self, name: str):
            return _FakeCol(self.cols.setdefault(name, {}))

    fs = _FakeFS()
    inst_a = MemoryRepo(persist=False)
    inst_a._firestore_db = fs
    inst_a.save_telegram_link("chat_777", {"chat_id": "chat_777", "household_id": "hh_fs", "telegram_first_name": "Mai"})
    inst_a.set_period_lock("hh_fs", "2026-12", locked=True, actor="Mai")

    inst_b = MemoryRepo(persist=False)
    inst_b._firestore_db = fs
    assert any(l["chat_id"] == "chat_777" for l in inst_b.list_telegram_links())
    assert "hh_fs:2026-12" in inst_b.list_household_locks("hh_fs")


@pytest.mark.asyncio
async def test_backup_restore_anti_escalation_safe_zip_and_s2d_unit():
    repo.reset_to_seed()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        hid = await _register_and_get_hid(client, "0905333444")

        repo.save_document(
            DocumentRecord(
                id="doc_missing_file",
                household_id=hid,
                kind="image",
                mime_type="image/jpeg",
                sha256="missing_sha",
                storage_path=f"{hid}/does_not_exist.jpg",
                uploaded_at="2026-12-09T09:00:00Z",
            )
        )
        repo.save_transaction(
            Transaction(
                id="tx_s2d_unit",
                household_id=hid,
                document_id="doc_missing_file",
                linked_document_ids=["doc_missing_file"],
                date="2026-12-09",
                type="expense",
                category="nhap_hang",
                tax_group="khong_tinh_thue",
                amount_vnd=360_000,
                counterparty="Minh Phát",
                items=[Item(name="Cà phê hạt", unit="kg", quantity=2, unit_price_vnd=180_000, line_total_vnd=360_000)],
                status="recorded",
                created_at="2026-12-09T09:00:00Z",
                updated_at="2026-12-09T09:00:00Z",
            )
        )
        repo.set_period_lock(hid, "2026-11", locked=True, actor="Chủ hộ")

        # Export Excel & resilient ZIP (missing image should NOT crash with 500)
        xlsx = generate_tt152_excel(repo, month="2026-12", household_id=hid)
        wb = load_workbook(io.BytesIO(xlsx))
        ws_s2d = wb["S2d-HKD_VatLieuHangHoa"]
        assert ws_s2d.cell(row=6, column=5).value == "kg"

        z_bytes = generate_export_zip(repo, month="2026-12", household_id=hid)
        with zipfile.ZipFile(io.BytesIO(z_bytes), "r") as zf:
            csv_txt = zf.read("doi_chieu_chung_tu.csv").decode("utf-8-sig")
            assert "[Thiếu tệp gốc: doc_missing_file]" in csv_txt

        # Backup & wipe then Restore JSON (attempting plan="pro" + cross-tenant household_id must be blocked)
        backup = (await client.get("/api/household/backup")).json()
        assert len(backup["transactions"]) == 1
        assert f"{hid}:2026-11" in backup["locked_periods"]

        repo.delete_transaction("tx_s2d_unit")
        repo.set_period_lock(hid, "2026-11", locked=False)

        tampered_tx = dict(backup["transactions"][0])
        tampered_tx["household_id"] = "hh_other_tenant"
        r_res = await client.post(
            "/api/household/restore",
            json={
                "household": {"name": "Quán Sau Restore", "plan": "pro"},
                "transactions": [tampered_tx],
                "locked_periods": backup["locked_periods"],
            },
        )
        assert r_res.status_code == 200
        res_body = r_res.json()
        assert res_body["restored_transactions"] == 1
        assert res_body["restored_locks"] == 1
        assert repo.get_household(hid)["plan"] == "free"
        restored = repo.get_transaction("tx_s2d_unit")
        assert restored is not None and restored.household_id == hid


@pytest.mark.asyncio
async def test_multi_turn_agent_chat_and_report_skip_ai_summary(monkeypatch):
    repo.reset_to_seed()
    called_summary = 0

    async def _fake_summary(*args, **kwargs):
        nonlocal called_summary
        called_summary += 1
        return "Tóm tắt AI"

    monkeypatch.setattr("backend.app.services.report.summarize_report", _fake_summary)

    rep_fast = await build_report(repo=repo, household_id="hh_x", period="month", anchor="2026-12-09", include_ai_summary=False)
    assert rep_fast.summary_text is None
    assert called_summary == 0

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await _register_and_get_hid(client, "0905444555")
        r_chat = await client.post(
            "/api/agent/chat",
            json={
                "message": "Tháng này tình hình thu chi và thuế sao rồi?",
                "month": "2026-12",
                "history": [{"role": "user", "text": "Chào Keiki"}],
            },
        )
        assert r_chat.status_code == 200
        assert "Doanh thu" in r_chat.json()["reply"]
        # Internal chat tools pass include_ai_summary=False -> zero wasted summary calls
        assert called_summary == 0
