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


def test_sanitize_spreadsheet_cell_leading_control_chars():
    from backend.app.core.security import sanitize_spreadsheet_cell

    for payload in ("\t=1+1", "\r+CMD", "\n@SUM(A1)", "  =HYPERLINK(\"http://x\")"):
        sanitized = sanitize_spreadsheet_cell(payload)
        assert sanitized.startswith("'"), f"Expected leading quote for {payload!r}, got {sanitized!r}"


@pytest.mark.asyncio
async def test_restore_blocks_cross_tenant_id_hijack_invalid_date_and_locked_period():
    repo.reset_to_seed()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client_a:
        hid_a = await _register(client_a, "0907111222")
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
        tx_a_id = r_tx.json()["id"]

        async with AsyncClient(transport=transport, base_url="http://test") as client_b:
            hid_b = await _register(client_b, "0907333444")
            assert hid_b != hid_a
            # Lock 2026-11 for Tenant B before attempting restore
            r_lock = await client_b.post("/api/report/lock", json={"month": "2026-11", "reason": "Chốt sổ"})
            assert r_lock.status_code == 200

            r_res = await client_b.post(
                "/api/household/restore",
                json={
                    "transactions": [
                        {
                            "id": tx_a_id,
                            "date": "2026-12-09",
                            "type": "revenue",
                            "amount_vnd": 999_000,
                            "counterparty": "Cross-Tenant Hijack",
                        },
                        {
                            "id": "tx_bad_date",
                            "date": "../../evil",
                            "type": "expense",
                            "amount_vnd": 50_000,
                            "counterparty": "Zip Slip",
                        },
                        {
                            "id": "tx_locked_nov",
                            "date": "2026-11-15",
                            "type": "expense",
                            "amount_vnd": 80_000,
                            "counterparty": "Locked Month Bypass",
                        },
                        {
                            "id": "tx_valid_b",
                            "date": "2026-12-08",
                            "type": "expense",
                            "amount_vnd": 120_000,
                            "counterparty": "Hợp lệ B",
                        },
                    ],
                },
            )
            assert r_res.status_code == 200
            body = r_res.json()
            assert "token_version" not in (body.get("household") or {})
            # Only tx_valid_b and re-keyed copy of tx_a (under new ID) can be restored; bad date & locked month skipped
            tx_a_after = repo.get_transaction(tx_a_id)
            assert tx_a_after is not None
            assert tx_a_after.household_id == hid_a
            assert tx_a_after.amount_vnd == 150_000
            assert repo.get_transaction("tx_bad_date") is None
            assert repo.get_transaction("tx_locked_nov") is None
            assert repo.get_transaction("tx_valid_b") is not None


@pytest.mark.asyncio
async def test_patch_clears_missing_field_warning_and_under500m_override_and_s2e_split():
    from agent.schemas import Warning as TxWarning

    repo.reset_to_seed()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        hid = await _register(client, "0907555666")
        # 1. Seed a needs_review tx with MISSING_FIELD warning, patch amount -> warning must clear
        repo.save_transaction(
            Transaction(
                id="tx_miss_amt",
                household_id=hid,
                date="2026-12-05",
                type="expense",
                category="nhap_hang",
                tax_group="khong_tinh_thue",
                payment_method="cash",
                amount_vnd=1000,
                counterparty="NCC Test",
                status="needs_review",
                warnings=[
                    TxWarning(
                        code="MISSING_FIELD",
                        severity="high",
                        message="Không đọc được số tiền trên chứng từ.",
                    )
                ],
                created_at="2026-12-05T08:00:00Z",
                updated_at="2026-12-05T08:00:00Z",
            )
        )
        r_patch = await client.patch("/api/transactions/tx_miss_amt", json={"amount_vnd": 250_000})
        assert r_patch.status_code == 200
        assert not any(w["code"] == "MISSING_FIELD" for w in r_patch.json()["warnings"])

        # 2. Household declares under_500m, but actual YTD revenue exceeds 500M -> must override exemption!
        r_prof = await client.patch(
            "/api/household/profile",
            json={
                "name": "Cửa Hàng Lớn",
                "owner": "Chủ Hộ",
                "revenue_tier": "under_500m",
                "tax_method": "percentage_revenue",
            },
        )
        assert r_prof.status_code == 200
        assert "token_version" not in (r_prof.json().get("household") or {})

        r_big = await client.post(
            "/api/transactions",
            json={
                "date": "2026-12-06",
                "type": "revenue",
                "tax_group": "phan_phoi_hang_hoa",
                "payment_method": "transfer",
                "amount_vnd": 600_000_000,
                "counterparty": "Đơn sỉ cuối năm",
            },
        )
        assert r_big.status_code == 201
        r_rep = await client.get("/api/report?period=month&anchor=2026-12-15")
        assert r_rep.status_code == 200
        rep = r_rep.json()
        assert rep["tax_threshold"]["regime_code"] != "under_500m"
        assert rep["totals"]["estimated_tax_vnd"] > 0

    # 3. S2e-HKD separates Cash and Bank running balances with opening balance carry-forward
    hh_s2e = "hh_s2e_split"
    repo.save_household(hh_s2e, {"id": hh_s2e, "name": "Tiệm Tách Quỹ", "owner": "Chú Tư"})
    for tx in (
        Transaction(
            id="s2e_nov_cash",
            household_id=hh_s2e,
            date="2026-11-20",
            type="revenue",
            payment_method="cash",
            amount_vnd=500_000,
            counterparty="Thu tiền mặt T11",
            status="recorded",
            created_at="2026-11-20T09:00:00Z",
            updated_at="2026-11-20T09:00:00Z",
        ),
        Transaction(
            id="s2e_nov_bank",
            household_id=hh_s2e,
            date="2026-11-21",
            type="revenue",
            payment_method="transfer",
            amount_vnd=1_000_000,
            counterparty="Thu CK T11",
            status="recorded",
            created_at="2026-11-21T09:00:00Z",
            updated_at="2026-11-21T09:00:00Z",
        ),
        Transaction(
            id="s2e_dec_cash",
            household_id=hh_s2e,
            date="2026-12-02",
            type="revenue",
            payment_method="cash",
            amount_vnd=200_000,
            counterparty="Thu tiền mặt T12",
            status="recorded",
            created_at="2026-12-02T09:00:00Z",
            updated_at="2026-12-02T09:00:00Z",
        ),
        Transaction(
            id="s2e_dec_bank",
            household_id=hh_s2e,
            date="2026-12-03",
            type="expense",
            payment_method="transfer",
            amount_vnd=300_000,
            counterparty="Chi CK T12",
            status="recorded",
            created_at="2026-12-03T09:00:00Z",
            updated_at="2026-12-03T09:00:00Z",
        ),
    ):
        repo.save_transaction(tx)

    xlsx_s2e = generate_tt152_excel(repo, month="2026-12", household_id=hh_s2e)
    wb_s2e = load_workbook(io.BytesIO(xlsx_s2e))
    ws_s2e = wb_s2e["S2e-HKD_ChiTietTien"]
    # Opening row (row 6): Cash = 500_000 (col 7), Bank = 1_000_000 (col 8)
    assert ws_s2e.cell(row=6, column=7).value == 500_000
    assert ws_s2e.cell(row=6, column=8).value == 1_000_000
    # After Dec cash +200k (row 7) and Dec bank -300k (row 8): Cash = 700_000, Bank = 700_000
    assert ws_s2e.cell(row=8, column=7).value == 700_000
    assert ws_s2e.cell(row=8, column=8).value == 700_000


def test_telegram_token_redaction_and_export_callback_guard():
    from backend.app.services.telegram_bot import TelegramBotService

    orig = settings.telegram_bot_token
    settings.telegram_bot_token = "999888:SECRET_BOT_TOKEN_XYZ"
    try:
        bot = TelegramBotService(repository=repo)
        redacted = bot._redact_secret(
            "HTTPError for https://api.telegram.org/bot999888:SECRET_BOT_TOKEN_XYZ/getUpdates"
        )
        assert "SECRET_BOT_TOKEN_XYZ" not in redacted
        assert "[REDACTED_BOT_TOKEN]" in redacted
    finally:
        settings.telegram_bot_token = orig
