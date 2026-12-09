from __future__ import annotations

import io
import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook

from agent.schemas import Item, Transaction
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.repositories.memory import repo
from backend.app.services.exporter import generate_tt152_excel


async def _register(client: AsyncClient, phone: str) -> str:
    r = await client.post(
        "/api/auth/register",
        json={
            "phone": phone,
            "password": "StrongPassword!123",
            "owner": "Chủ Quán Bảo Mật",
            "name": "Quán Test Security",
        },
    )
    assert r.status_code == 200
    return str(r.json()["household"]["id"])


@pytest.mark.asyncio
async def test_cross_tenant_isolation_and_csrf_origin_guard():
    repo.reset_to_seed()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client_a:
        hid_a = await _register(client_a, "0906111222")
        r_tx = await client_a.post(
            "/api/transactions",
            json={
                "date": "2026-12-09",
                "type": "revenue",
                "tax_group": "phan_phoi_hang_hoa",
                "payment_method": "cash",
                "amount_vnd": 150_000,
                "counterparty": "Khách A",
            },
        )
        assert r_tx.status_code == 201
        tx_a = r_tx.json()["id"]

        # Form POST cookie-auth without Origin/Referer must be blocked by CSRF shield
        r_csrf = await client_a.post(
            "/api/telegram/connect",
            data={"action": "generate"},
        )
        assert r_csrf.status_code == 403

        # With valid Origin, HTML form action returns clear notice if bot token missing
        orig_token = settings.telegram_bot_token
        settings.telegram_bot_token = ""
        try:
            r_tg = await client_a.post(
                "/api/telegram/connect",
                data={"action": "generate"},
                headers={"Origin": "http://test"},
            )
            assert r_tg.status_code == 200
            assert "TELEGRAM_BOT_TOKEN" in r_tg.text
        finally:
            settings.telegram_bot_token = orig_token

        # Tenant B cannot read/patch/delete/restore Tenant A's transactions
        async with AsyncClient(transport=transport, base_url="http://test") as client_b:
            hid_b = await _register(client_b, "0906333444")
            assert hid_b != hid_a
            assert (await client_b.patch(f"/api/transactions/{tx_a}", json={"amount_vnd": 999})).status_code == 404
            assert (await client_b.delete(f"/api/transactions/{tx_a}")).status_code == 404
            assert (await client_b.post(f"/api/transactions/{tx_a}/restore")).status_code == 404


def test_excel_formula_injection_sanitization_includes_item_unit():
    mem = repo
    mem.save_transaction(
        Transaction(
            id="tx_inj",
            household_id="hh_inj",
            date="2026-12-09",
            type="expense",
            category="nhap_hang",
            tax_group="khong_tinh_thue",
            amount_vnd=100_000,
            counterparty="=CMD|'/C calc'!A0",
            items=[
                Item(
                    name="+1+1",
                    unit="@SUM(1+1)",
                    quantity=1,
                    unit_price_vnd=100_000,
                    line_total_vnd=100_000,
                )
            ],
            status="recorded",
            created_at="2026-12-09T10:00:00Z",
            updated_at="2026-12-09T10:00:00Z",
        )
    )
    xlsx = generate_tt152_excel(mem, month="2026-12", household_id="hh_inj")
    wb = load_workbook(io.BytesIO(xlsx))
    ws_s2d = wb["S2d-HKD_VatLieuHangHoa"]
    for col in (3, 4, 5):
        cell_val = str(ws_s2d.cell(row=6, column=col).value)
        assert cell_val.startswith("'"), f"Formula prefix not neutralized in col {col}: {cell_val}"
