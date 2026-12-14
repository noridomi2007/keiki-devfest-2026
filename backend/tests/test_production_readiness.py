from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from agent.schemas import AuditLogEntry, Transaction
from backend.app.core.config import settings
from backend.app.core.security import (
    _REVOKED_JTIS,
    create_session_token,
    rate_limiter,
    register_session_persistence_hooks,
    revoke_session_token,
    verify_session_token,
)
from backend.app.main import app
from backend.app.repositories.memory import MemoryRepo, repo
from backend.app.routers import auth as auth_router
from backend.app.routers import tts as tts_router


def test_sqlite_wal_persistence_and_revoked_jti_survival(tmp_path: Path):
    """Verify SQLite WAL persists entities & revoked session JTIs across restarts and migrates legacy JSON."""
    db_path = tmp_path / "keiki_wal_test.db"
    writer = MemoryRepo(persist=True, db_file=db_path)

    hid = "hh_sqlite_1"
    writer.save_household(hid, {"id": hid, "name": "Tiệm Gạo SQLite", "owner": "Cô Lan"})
    writer.save_user(
        "0911222333",
        {
            "phone": "0911222333",
            "household_id": hid,
            "salt": "aa" * 16,
            "password_hash": "bb" * 32,
            "owner": "Cô Lan",
        },
    )
    now_iso = "2026-11-15T10:00:00Z"
    writer.save_transaction(
        Transaction(
            id="txn_sql_1",
            household_id=hid,
            date="2026-11-15",
            type="revenue",
            amount_vnd=850_000,
            counterparty="Khách lẻ",
            status="recorded",
            audit_log=[AuditLogEntry(timestamp=now_iso, action="created", actor="Cô Lan", summary="Ghi tay")],
            created_at=now_iso,
            updated_at=now_iso,
        )
    )
    writer.set_period_lock(hid, "2026-11", True, actor="Cô Lan")
    ok, _ = writer.consume_ai_quota(hid, "scan", month="2026-11")
    assert ok is True

    # Revoke a session token and persist its JTI into SQLite
    tok = create_session_token(household_id=hid, owner="Cô Lan")
    claims = verify_session_token(tok)
    assert claims is not None
    writer.save_revoked_jti(str(claims["jti"]), int(claims["exp"]))

    # Simulate cold server restart using a brand new MemoryRepo pointed at the same SQLite DB
    reader = MemoryRepo(persist=True, db_file=db_path)
    assert reader.get_household(hid)["name"] == "Tiệm Gạo SQLite"
    assert reader.get_user_by_phone("0911222333") is not None
    assert reader.get_transaction("txn_sql_1") is not None
    assert reader.is_period_locked(hid, "2026-11") is True
    assert reader.get_ai_usage(hid, "2026-11")["ai_scans"] == 1

    # Even after wiping RAM caches, durable SQLite lookup rejects the revoked JTI!
    _REVOKED_JTIS.clear()
    reader.revoked_jtis.clear()
    assert reader.is_jti_revoked(str(claims["jti"])) is True

    # Also test automatic one-time migration from legacy JSON state file
    legacy_json = tmp_path / "legacy_state.json"
    legacy_db = tmp_path / "legacy_state.db"
    legacy_json.write_text(
        json.dumps(
            {
                "households": {"hh_leg": {"id": "hh_leg", "name": "Tiệm Legacy", "owner": "Chú Ba"}},
                "users": {},
                "documents": {},
                "transactions": {},
                "locked_periods": {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    migrated = MemoryRepo(persist=True, state_file=legacy_json, db_file=legacy_db)
    assert migrated.get_household("hh_leg")["name"] == "Tiệm Legacy"
    assert legacy_db.exists()

    reopened = MemoryRepo(persist=True, state_file=tmp_path / "missing.json", db_file=legacy_db)
    assert reopened.get_household("hh_leg")["name"] == "Tiệm Legacy"


def test_entity_level_firestore_multi_instance_coherence():
    """Verify two separate MemoryRepo instances share entity-level Firestore collections without split-brain."""

    class _FakeSnap:
        def __init__(self, data: dict[str, Any] | None):
            self._data = data
            self.exists = data is not None

        def to_dict(self):
            return dict(self._data) if self._data is not None else None

    class _FakeDocRef:
        def __init__(self, store: dict[str, dict[str, Any]], doc_id: str):
            self._store = store
            self._doc_id = doc_id

        def set(self, data: dict[str, Any]):
            self._store[self._doc_id] = dict(data)

        def get(self):
            return _FakeSnap(self._store.get(self._doc_id))

        def delete(self):
            self._store.pop(self._doc_id, None)

    class _FakeQuery:
        def __init__(self, store: dict[str, dict[str, Any]], field: str, value: Any):
            self._store = store
            self._field = field
            self._value = value

        def stream(self):
            return [
                _FakeSnap(doc)
                for doc in self._store.values()
                if doc.get(self._field) == self._value
            ]

    class _FakeCollection:
        def __init__(self, store: dict[str, dict[str, Any]]):
            self._store = store

        def document(self, doc_id: str):
            return _FakeDocRef(self._store, doc_id)

        def where(self, field: str, op: str, value: Any):
            assert op == "=="
            return _FakeQuery(self._store, field, value)

    class _FakeEntityFirestore:
        def __init__(self):
            self.collections: dict[str, dict[str, dict[str, Any]]] = {}

        def collection(self, name: str):
            return _FakeCollection(self.collections.setdefault(name, {}))

        def batch(self):
            return object()

    shared_fs = _FakeEntityFirestore()
    instance_a = MemoryRepo(persist=False)
    instance_a._persistence_enabled = True
    instance_a._firestore_db = shared_fs

    instance_b = MemoryRepo(persist=False)
    instance_b._persistence_enabled = True
    instance_b._firestore_db = shared_fs

    assert instance_a._entity_firestore is True
    assert instance_b._entity_firestore is True

    # Instance A writes household, user, transaction, revoked JTI, and AI quota
    hid = "hh_multi_1"
    instance_a.save_household(hid, {"id": hid, "name": "Quán Multi-Instance", "owner": "Anh Minh"})
    instance_a.save_user("0988111222", {"phone": "0988111222", "household_id": hid, "owner": "Anh Minh"})
    now_iso = "2026-11-20T09:00:00Z"
    instance_a.save_transaction(
        Transaction(
            id="txn_fs_1",
            household_id=hid,
            date="2026-11-20",
            type="expense",
            amount_vnd=320_000,
            counterparty="Đại lý Cà Phê",
            status="recorded",
            created_at=now_iso,
            updated_at=now_iso,
        )
    )
    instance_a.save_revoked_jti("jti_shared_dead", int(time.time()) + 3600)
    instance_a.consume_ai_quota(hid, "scan", month="2026-11")

    # Instance B reads fresh state directly from entity collections
    assert instance_b.get_household(hid)["name"] == "Quán Multi-Instance"
    assert instance_b.get_user_by_phone("0988111222") is not None
    txs_b = instance_b.list_transactions(household_id=hid)
    assert len(txs_b) == 1 and txs_b[0].id == "txn_fs_1"
    assert instance_b.is_jti_revoked("jti_shared_dead") is True
    assert instance_b.get_quota_summary(hid, month="2026-11")["ai_scans_used"] == 1

    # Ensure monolithic snapshot collection was NOT used
    assert "keiki_state" not in shared_fs.collections
    assert "txn_fs_1" in shared_fs.collections[MemoryRepo.COL_TRANSACTIONS]


@pytest.mark.asyncio
async def test_forgot_password_otp_flow_and_token_revocation(monkeypatch: pytest.MonkeyPatch):
    """Verify forgot-password OTP hashing, anti-enumeration, lockout reset, and old-session revocation."""
    repo.reset_to_seed()
    rate_limiter.reset()
    sent_otps: list[tuple[str, str, str]] = []

    async def _fake_deliver(norm_phone: str, otp_code: str, purpose: str):
        sent_otps.append((norm_phone, otp_code, purpose))
        return True, "zalo_zns"

    monkeypatch.setattr(auth_router, "_deliver_otp", _fake_deliver)

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_reg = await client.post(
                "/api/auth/register",
                json={
                    "phone": "0907778889",
                    "password": "OldStrongPassword!1",
                    "owner": "Chị Hoa",
                    "name": "Tiệm Hoa Tươi",
                },
            )
            assert r_reg.status_code == 200
            old_cookie = r_reg.cookies.get("keiki_session")
            assert old_cookie

            # Trigger 5 failed logins to lock account
            async with AsyncClient(transport=transport, base_url="http://test") as anon:
                for _ in range(5):
                    r_bad = await anon.post(
                        "/api/auth/login",
                        json={"phone": "0907778889", "password": "WrongPassword99", "auth_method": "phone"},
                    )
                    assert r_bad.status_code == 401
                r_locked = await anon.post(
                    "/api/auth/login",
                    json={"phone": "0907778889", "password": "OldStrongPassword!1", "auth_method": "phone"},
                )
                assert r_locked.status_code == 429
                assert r_locked.json()["error"]["code"] == "ACCOUNT_TEMPORARILY_LOCKED"

                # Anti-enumeration: unknown phone returns identical 200 OK without delivering OTP
                r_unknown = await anon.post("/api/auth/forgot-password/request", json={"phone": "0999888777"})
                assert r_unknown.status_code == 200
                assert len(sent_otps) == 0

                # Registered phone delivers 6-digit OTP & stores ONLY HMAC hash
                r_req = await anon.post("/api/auth/forgot-password/request", json={"phone": "0907778889"})
                assert r_req.status_code == 200
                assert len(sent_otps) == 1
                phone_sent, otp_code, purpose = sent_otps[0]
                assert phone_sent == "0907778889"
                assert purpose == "reset"
                assert len(otp_code) == 6 and otp_code.isdigit()

                stored_otp = repo.get_otp("reset:0907778889")
                assert stored_otp is not None
                assert otp_code not in json.dumps(stored_otp)

                # Wrong OTP is rejected
                wrong_otp = "000000" if otp_code != "000000" else "999999"
                r_wrong = await anon.post(
                    "/api/auth/forgot-password/confirm",
                    json={"phone": "0907778889", "otp_code": wrong_otp, "new_password": "BrandNewPassword!2"},
                )
                assert r_wrong.status_code == 400
                assert r_wrong.json()["error"]["code"] == "INVALID_OR_EXPIRED_OTP"

                # Valid OTP resets password, clears lockout, bumps token_version, and signs in
                r_ok = await anon.post(
                    "/api/auth/forgot-password/confirm",
                    json={"phone": "0907778889", "otp_code": otp_code, "new_password": "BrandNewPassword!2"},
                )
                assert r_ok.status_code == 200
                assert r_ok.cookies.get("keiki_session")

                # OTP cannot be replayed
                r_replay = await anon.post(
                    "/api/auth/forgot-password/confirm",
                    json={"phone": "0907778889", "otp_code": otp_code, "new_password": "AnotherPassword!3"},
                )
                assert r_replay.status_code == 400

                # Lockout was cleared -> login with new password works immediately
                r_new_login = await anon.post(
                    "/api/auth/login",
                    json={"phone": "0907778889", "password": "BrandNewPassword!2", "auth_method": "phone"},
                )
                assert r_new_login.status_code == 200

            # Old session cookie from before reset MUST be rejected (401)
            r_old = await client.get("/api/transactions")
            assert r_old.status_code == 401
    finally:
        rate_limiter.reset()
        repo.reset_to_seed()


@pytest.mark.asyncio
async def test_monthly_ai_quota_enforcement():
    """Verify per-household monthly AI scan & chat quotas block over-limit usage while allowing manual entries."""
    repo.reset_to_seed()
    rate_limiter.reset()
    orig_enforce = settings.enforce_ai_quota
    orig_scans = settings.free_monthly_ai_scans
    orig_chats = settings.free_monthly_ai_chats
    settings.enforce_ai_quota = True
    settings.free_monthly_ai_scans = 2
    settings.free_monthly_ai_chats = 2

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_reg = await client.post(
                "/api/auth/register",
                json={
                    "phone": "0903334445",
                    "password": "QuotaPassword!123",
                    "owner": "Anh Dũng",
                    "name": "Cửa hàng Quota",
                },
            )
            assert r_reg.status_code == 200

            st0 = (await client.get("/api/settings/status")).json()
            assert st0["quota"]["ai_scans_limit"] == 2
            assert st0["quota"]["ai_scans_used"] == 0

            # First 2 AI voice-text scans succeed; 3rd hits 429 MONTHLY_AI_QUOTA_EXCEEDED
            for i in range(2):
                r_v = await client.post(
                    "/api/documents/voice-text",
                    json={"transcript": f"Thu tiền bán cà phê đơn {i + 1} giá 50 ngàn"},
                )
                assert r_v.status_code == 201

            r_v3 = await client.post(
                "/api/documents/voice-text",
                json={"transcript": "Thu tiền bán cà phê đơn 3 giá 50 ngàn"},
            )
            assert r_v3.status_code == 429
            assert r_v3.json()["error"]["code"] == "MONTHLY_AI_QUOTA_EXCEEDED"

            # Manual transaction creation remains UNLIMITED even when AI quota is 0
            r_man = await client.post(
                "/api/transactions",
                json={
                    "date": "2026-11-18",
                    "type": "revenue",
                    "payment_method": "cash",
                    "amount_vnd": 150_000,
                    "counterparty": "Bán thủ công",
                },
            )
            assert r_man.status_code == 201

            # First 2 AI agent chats succeed; 3rd hits 429 MONTHLY_AI_QUOTA_EXCEEDED
            for _ in range(2):
                r_c = await client.post(
                    "/api/agent/chat",
                    json={"message": "Tình hình thu chi tháng này ra sao?", "month": "2026-11"},
                )
                assert r_c.status_code == 200
            r_c3 = await client.post(
                "/api/agent/chat",
                json={"message": "Tình hình thu chi tháng này ra sao?", "month": "2026-11"},
            )
            assert r_c3.status_code == 429
            assert r_c3.json()["error"]["code"] == "MONTHLY_AI_QUOTA_EXCEEDED"
    finally:
        settings.enforce_ai_quota = orig_enforce
        settings.free_monthly_ai_scans = orig_scans
        settings.free_monthly_ai_chats = orig_chats
        rate_limiter.reset()
        repo.reset_to_seed()


@pytest.mark.asyncio
async def test_official_google_cloud_tts_and_lru_cache(monkeypatch: pytest.MonkeyPatch):
    """Verify official Google Cloud Text-to-Speech REST call and bounded LRU cache hit."""
    repo.reset_to_seed()
    rate_limiter.reset()
    tts_router.clear_tts_cache()
    orig_key = settings.google_tts_api_key
    orig_voice = settings.google_tts_voice
    settings.google_tts_api_key = "test-google-tts-api-key"
    settings.google_tts_voice = "vi-VN-Neural2-A"

    fake_mp3 = b"ID3\x03\x00\x00\x00\x00\x00\x21" + b"\xff\xfb\x90\x00" * 40
    post_calls: list[dict[str, Any]] = []

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"audioContent": base64.b64encode(fake_mp3).decode("ascii")}

    orig_post = tts_router.httpx.AsyncClient.post

    async def _fake_post(self, url, *, headers=None, json=None, **kwargs):
        if str(url) == tts_router._GOOGLE_CLOUD_TTS_URL:
            post_calls.append({"url": str(url), "headers": headers or {}, "json": json or {}})
            return _FakeResp()
        return await orig_post(self, url, headers=headers, json=json, **kwargs)

    monkeypatch.setattr(tts_router.httpx.AsyncClient, "post", _fake_post)

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_reg = await client.post(
                "/api/auth/register",
                json={
                    "phone": "0906667778",
                    "password": "TtsPassword!123",
                    "owner": "Cô Tư",
                    "name": "Quán Bún Cô Tư",
                },
            )
            assert r_reg.status_code == 200

            r1 = await client.get("/api/tts", params={"text": "Keiki đã ghi nhận hóa đơn 250 nghìn đồng."})
            assert r1.status_code == 200
            assert r1.content == fake_mp3
            assert r1.headers.get("x-tts-provider") == "google-cloud-tts"
            assert r1.headers.get("x-tts-cache") == "MISS"
            assert len(post_calls) == 1
            assert post_calls[0]["url"] == "https://texttospeech.googleapis.com/v1/text:synthesize"
            assert post_calls[0]["headers"].get("X-Goog-Api-Key") == "test-google-tts-api-key"
            assert post_calls[0]["json"]["voice"]["name"] == "vi-VN-Neural2-A"

            # Second identical call MUST be served directly from LRU cache (zero extra upstream calls)
            r2 = await client.get("/api/tts", params={"text": "Keiki đã ghi nhận hóa đơn 250 nghìn đồng."})
            assert r2.status_code == 200
            assert r2.content == fake_mp3
            assert r2.headers.get("x-tts-cache") == "HIT"
            assert len(post_calls) == 1
    finally:
        tts_router.clear_tts_cache()
        settings.google_tts_api_key = orig_key
        settings.google_tts_voice = orig_voice
        rate_limiter.reset()
        repo.reset_to_seed()


@pytest.mark.asyncio
async def test_soft_delete_trash_restore_and_line_item_edit():
    """Verify soft-deleted transactions can be restored (respecting period locks) and line items edited."""
    repo.reset_to_seed()
    rate_limiter.reset()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_reg = await client.post(
                "/api/auth/register",
                json={
                    "phone": "0904445556",
                    "password": "TrashPassword!123",
                    "owner": "Chú Bảy",
                    "name": "Tạp Hóa Chú Bảy",
                },
            )
            assert r_reg.status_code == 200

            # 1. Create manual transaction and edit its line items
            r_create = await client.post(
                "/api/transactions",
                json={
                    "date": "2026-11-19",
                    "type": "expense",
                    "payment_method": "cash",
                    "amount_vnd": 200_000,
                    "counterparty": "Đại lý Gạo",
                },
            )
            assert r_create.status_code == 201
            tx_id = r_create.json()["id"]

            r_patch = await client.patch(
                f"/api/transactions/{tx_id}",
                json={
                    "amount_vnd": 350_000,
                    "items": [
                        {"name": "Gạo ST25", "quantity": 10, "unit_price_vnd": 25_000, "line_total_vnd": 250_000},
                        {"name": "Dầu ăn 2L", "quantity": 2, "unit_price_vnd": 50_000, "line_total_vnd": 100_000},
                    ],
                },
            )
            assert r_patch.status_code == 200
            patched = r_patch.json()
            assert patched["amount_vnd"] == 350_000
            assert len(patched["items"]) == 2
            assert any(e["action"] == "edited" for e in patched["audit_log"])

            # 2. Soft-delete moves it to Trash (status=rejected)
            r_del = await client.delete(f"/api/transactions/{tx_id}")
            assert r_del.status_code == 204

            active_ids = [t["id"] for t in (await client.get("/api/transactions")).json()["items"]]
            trash_ids = [t["id"] for t in (await client.get("/api/transactions?status=rejected")).json()["items"]]
            assert tx_id not in active_ids
            assert tx_id in trash_ids

            # 3. Restore MUST be blocked when period is locked (409 PERIOD_LOCKED)
            r_lock = await client.post("/api/report/lock", json={"month": "2026-11"})
            assert r_lock.status_code == 200
            r_res_locked = await client.post(f"/api/transactions/{tx_id}/restore")
            assert r_res_locked.status_code == 409
            assert r_res_locked.json()["error"]["code"] == "PERIOD_LOCKED"

            # 4. Unlock period and restore cleanly with 'restored' Audit Trail entry
            r_unlock = await client.post("/api/report/unlock", json={"month": "2026-11"})
            assert r_unlock.status_code == 200
            r_res = await client.post(f"/api/transactions/{tx_id}/restore")
            assert r_res.status_code == 200
            restored = r_res.json()
            assert restored["status"] == "recorded"
            assert any(e["action"] == "restored" for e in restored["audit_log"])

            active_ids_after = [t["id"] for t in (await client.get("/api/transactions")).json()["items"]]
            trash_ids_after = [t["id"] for t in (await client.get("/api/transactions?status=rejected")).json()["items"]]
            assert tx_id in active_ids_after
            assert tx_id not in trash_ids_after
    finally:
        rate_limiter.reset()
        repo.reset_to_seed()


def test_durable_eviction_preserves_sqlite_data(tmp_path: Path):
    """RAM cache eviction in durable SQLite mode must NEVER delete persisted transactions or documents."""
    from backend.app.models import DocumentRecord

    db_path = tmp_path / "evict_safe.db"
    test_repo = MemoryRepo(persist=True, db_file=db_path)
    test_repo.MAX_TRANSACTIONS_PER_HOUSEHOLD = 2
    test_repo.MAX_DOCUMENTS_PER_HOUSEHOLD = 2
    hid = "hh_durable_1"
    now_iso = "2026-12-01T10:00:00Z"

    for i in range(4):
        test_repo.save_document(
            DocumentRecord(
                id=f"doc_d_{i}",
                household_id=hid,
                kind="image",
                mime_type="image/jpeg",
                sha256=f"sha_{i}",
                storage_path=f"{hid}/doc_d_{i}.jpg",
                uploaded_at=now_iso,
            )
        )
        test_repo.save_transaction(
            Transaction(
                id=f"txn_d_{i}",
                household_id=hid,
                date=f"2026-12-0{i + 1}",
                type="revenue",
                amount_vnd=100_000 * (i + 1),
                counterparty=f"Khách {i}",
                status="recorded",
                created_at=now_iso,
                updated_at=now_iso,
            )
        )

    # RAM cache stays bounded, but ALL 4 rows remain intact and readable from SQLite
    assert len(test_repo.transactions) <= 2
    assert len(test_repo.documents) <= 2
    all_txs = test_repo.list_transactions(household_id=hid)
    assert len(all_txs) == 4
    assert test_repo.get_transaction("txn_d_0") is not None
    assert test_repo.get_document("doc_d_0") is not None

    # Same durability guarantee for households & users when RAM cache evicts
    test_repo.MAX_HOUSEHOLDS = 2
    test_repo.MAX_USERS = 2
    for i in range(4):
        h_i = f"hh_ev_{i}"
        ph_i = f"090111220{i}"
        test_repo.save_household(h_i, {"id": h_i, "name": f"Quán {i}", "owner": f"Chủ {i}"})
        test_repo.save_user(ph_i, {"phone": ph_i, "household_id": h_i, "owner": f"Chủ {i}"})
    assert test_repo.get_household("hh_ev_0")["name"] == "Quán 0"
    assert test_repo.get_user_by_phone("0901112200") is not None


@pytest.mark.asyncio
async def test_multi_instance_sse_polls_firestore_and_completes(monkeypatch: pytest.MonkeyPatch):
    """Instance B streaming a job started on Instance A must poll Firestore and emit done without hanging."""
    import asyncio as _asyncio
    from backend.app.models import JobEventRecord, JobRecord
    from backend.app.services.jobs import JobRunner

    class _FakeSnap:
        def __init__(self, data: dict[str, Any] | None):
            self._data = data
            self.exists = data is not None

        def to_dict(self):
            return dict(self._data) if self._data is not None else None

    class _FakeDocRef:
        def __init__(self, store: dict[str, dict[str, Any]], doc_id: str):
            self._store = store
            self._doc_id = doc_id

        def set(self, data: dict[str, Any]):
            self._store[self._doc_id] = dict(data)

        def get(self):
            return _FakeSnap(self._store.get(self._doc_id))

    class _FakeCol:
        def __init__(self, store: dict[str, dict[str, Any]]):
            self._store = store

        def document(self, doc_id: str):
            return _FakeDocRef(self._store, doc_id)

        def stream(self):
            return [_FakeSnap(v) for v in self._store.values()]

    class _FakeFS:
        def __init__(self):
            self.cols: dict[str, dict[str, dict[str, Any]]] = {}

        def collection(self, name: str):
            return _FakeCol(self.cols.setdefault(name, {}))

        def batch(self):
            return object()

    shared_fs = _FakeFS()
    repo_a = MemoryRepo(persist=False)
    repo_a._persistence_enabled = True
    repo_a._firestore_db = shared_fs

    repo_b = MemoryRepo(persist=False)
    repo_b._persistence_enabled = True
    repo_b._firestore_db = shared_fs

    # Speed up polling sleep for unit test
    orig_sleep = _asyncio.sleep

    async def _fast_sleep(_sec: float):
        await orig_sleep(0.01)

    monkeypatch.setattr("backend.app.services.jobs.asyncio.sleep", _fast_sleep)

    # Instance A creates running job
    job = JobRecord(id="job_cross_1", household_id="hh_x", document_id="doc_x", status="running", events=[])
    repo_a.save_job(job)

    # Instance B streams events for job_cross_1 (not in repo_b's local active jobs)
    runner_b = JobRunner(repo_b)

    async def _complete_on_instance_a():
        await orig_sleep(0.03)
        job.events.append(
            JobEventRecord(
                job_id="job_cross_1",
                seq=1,
                step="done",
                status="ok",
                message="Hoàn tất từ Instance A",
                data={"decision": "recorded"},
            )
        )
        job.status = "done"
        repo_a.save_job(job)

    writer_task = _asyncio.create_task(_complete_on_instance_a())
    received: list[dict[str, Any]] = []
    async for chunk in runner_b.stream_events("job_cross_1"):
        if chunk.startswith("data: "):
            received.append(json.loads(chunk[6:].strip()))
    await writer_task

    assert any(ev["step"] == "done" and ev["message"] == "Hoàn tất từ Instance A" for ev in received)

    # Also verify list_telegram_links() reads from Firestore on Instance B
    repo_a.save_telegram_link("chat_999", {"household_id": "hh_x", "telegram_first_name": "Lan"})
    links_b = repo_b.list_telegram_links()
    assert any(l["chat_id"] == "chat_999" for l in links_b)


@pytest.mark.asyncio
async def test_production_config_guard_api_404_and_telegram_dispatch(monkeypatch: pytest.MonkeyPatch):
    """Verify SESSION_SECRET fail-fast on Cloud Run, JSON 404 on unknown /api/* routes, and admin guard on dispatch."""
    from backend.app.core.config import validate_production_config

    orig_cloud = settings.is_cloud_run
    orig_admin = settings.admin_token
    try:
        settings.is_cloud_run = True
        monkeypatch.delenv("SESSION_SECRET", raising=False)
        with pytest.raises(RuntimeError, match="SESSION_SECRET"):
            validate_production_config()

        monkeypatch.setenv("SESSION_SECRET", "short")
        with pytest.raises(RuntimeError, match="SESSION_SECRET"):
            validate_production_config()

        monkeypatch.setenv("SESSION_SECRET", "a" * 64)
        validate_production_config()

        settings.is_cloud_run = False
        settings.admin_token = "super-secret-admin-token"
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_404 = await client.get("/api/this-route-does-not-exist")
            assert r_404.status_code == 404
            assert r_404.json()["error"]["code"] == "NOT_FOUND"

            r_forb = await client.post("/api/telegram/daily-summary/dispatch")
            assert r_forb.status_code == 403

            r_ok = await client.post(
                "/api/telegram/daily-summary/dispatch",
                headers={"X-Admin-Token": "super-secret-admin-token"},
            )
            assert r_ok.status_code == 200
            assert r_ok.json()["status"] == "ok"
    finally:
        settings.is_cloud_run = orig_cloud
        settings.admin_token = orig_admin


@pytest.mark.asyncio
async def test_user_readiness_password_revocation_missing_amount_guard_and_zip_resilience(tmp_path: Path):
    """Verify change-password cross-instance token revocation, missing-amount confirm guard, type-safe duplicate check, and resilient ZIP export."""
    import io
    import zipfile
    import openpyxl
    from agent.schemas import ExtractionResult, Warning
    from agent.tools.duplicates import check_duplicate

    repo.reset_to_seed()
    rate_limiter.reset()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Register, edit contact phone in profile, then change password -> old token must be invalid even after RAM flush!
            r_reg = await client.post(
                "/api/auth/register",
                json={
                    "phone": "0912345678",
                    "password": "InitialPassword!1",
                    "owner": "Anh Hoàng",
                    "name": "Tạp Hóa Hoàng Gia",
                },
            )
            assert r_reg.status_code == 200
            hid = r_reg.json()["household"]["id"]
            old_tok = create_session_token(household_id=hid, owner="Anh Hoàng", token_version=1)

            # Edit display phone in profile to a different hotline number
            r_prof = await client.patch(
                "/api/household/profile",
                json={"name": "Tạp Hóa Hoàng Gia", "owner": "Anh Hoàng", "phone": "0988777666"},
            )
            assert r_prof.status_code == 200

            r_chg = await client.post(
                "/api/auth/change-password",
                json={"current_password": "InitialPassword!1", "new_password": "UpdatedPassword!2"},
            )
            assert r_chg.status_code == 200
            # Verify household persisted token_version >= 2 (so fresh Cloud Run instances reject old_tok)
            assert repo.get_household_persisted_token_version(hid) >= 2
            assert verify_session_token(old_tok) is None

            # 2. Missing-amount placeholder (1000 VND + MISSING_FIELD) must block blind confirm until edited
            missing_tx = Transaction(
                id="txn_missing_amt",
                household_id=hid,
                date="2026-12-08",
                type="revenue",
                tax_group="phan_phoi_hang_hoa",
                amount_vnd=1000,
                counterparty="Khách lẻ",
                status="needs_review",
                warnings=[Warning(code="MISSING_FIELD", severity="high", message="Chứng từ còn thiếu thông tin: số tiền.")],
                created_at="2026-12-08T08:00:00Z",
                updated_at="2026-12-08T08:00:00Z",
            )
            repo.save_transaction(missing_tx)

            r_blind_confirm = await client.post("/api/transactions/txn_missing_amt/confirm")
            assert r_blind_confirm.status_code == 400
            assert r_blind_confirm.json()["error"]["code"] == "AMOUNT_REQUIRED_BEFORE_CONFIRM"

            # After patching the real amount, confirm succeeds cleanly
            r_patch_amt = await client.patch("/api/transactions/txn_missing_amt", json={"amount_vnd": 185_000})
            assert r_patch_amt.status_code == 200
            r_good_confirm = await client.post("/api/transactions/txn_missing_amt/confirm")
            assert r_good_confirm.status_code == 200
            assert r_good_confirm.json()["amount_vnd"] == 185_000
            assert r_good_confirm.json()["status"] == "recorded"

            # 3. Revenue vs Expense with identical amount/date must NOT trigger false CROSS_DUPLICATE
            exp_ext = ExtractionResult(
                date="2026-12-08",
                type="expense",
                amount_vnd=185_000,
                counterparty="Mua đá viên",
                payment_method="transfer",
            )
            dup_w, dup_id = await check_duplicate(exp_ext, repo=repo, household_id=hid, doc_kind="transfer")
            assert dup_w == [] and dup_id is None

            # 4. Patching an expense into revenue auto-fixes tax_group so Excel S2a & S2c match 100%,
            #    and a missing document file does not crash ZIP export
            from backend.app.models import DocumentRecord

            repo.save_document(
                DocumentRecord(
                    id="doc_missing_file",
                    household_id=hid,
                    kind="image",
                    mime_type="image/jpeg",
                    sha256="sha_missing",
                    storage_path=f"{hid}/does_not_exist_on_disk.jpg",
                    uploaded_at="2026-12-08T09:00:00Z",
                )
            )
            repo.save_transaction(
                Transaction(
                    id="txn_exp_to_rev",
                    household_id=hid,
                    document_id="doc_missing_file",
                    linked_document_ids=["doc_missing_file"],
                    date="2026-12-08",
                    type="expense",
                    category="nhap_hang",
                    tax_group="khong_tinh_thue",
                    amount_vnd=320_000,
                    counterparty="Đơn sỉ",
                    status="recorded",
                    created_at="2026-12-08T09:00:00Z",
                    updated_at="2026-12-08T09:00:00Z",
                )
            )
            r_flip = await client.patch("/api/transactions/txn_exp_to_rev", json={"type": "revenue"})
            assert r_flip.status_code == 200
            assert r_flip.json()["tax_group"] != "khong_tinh_thue"

            r_zip = await client.get("/api/export?month=2026-12&evidence=true")
            assert r_zip.status_code == 200
            with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
                csv_text = zf.read("doi_chieu_chung_tu.csv").decode("utf-8-sig")
                assert "[Thiếu tệp gốc: doc_missing_file]" in csv_text
                wb = openpyxl.load_workbook(io.BytesIO(zf.read("So_Ke_Toan_TT152_Keiki_2026-12.xlsx")))
                s2a = wb["S2a-HKD_DoanhThu"]
                s2c = wb["S2c-HKD_DoanhThuChiPhi"]
                assert s2a.cell(s2a.max_row - 2, 4).value == 505_000
                assert s2c.cell(s2c.max_row - 1, 5).value == 505_000

            # 5. Durable repo does NOT leak demo price_history.json into real user households
            durable_repo = MemoryRepo(persist=True, db_file=tmp_path / "real_user.db")
            pts = await durable_repo.price_history("hh_real", "ca phe hat 1kg")
            assert pts == []
    finally:
        rate_limiter.reset()
        repo.reset_to_seed()
