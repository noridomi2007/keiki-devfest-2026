from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from agent.normalize import normalize_text
from agent.schemas import PricePoint, TaxCodeInfo, Transaction
from backend.app.core.config import settings, vn_month_iso
from backend.app.core.security import (
    get_household_token_version,
    register_session_persistence_hooks,
    set_household_token_version,
)
from backend.app.models import DocumentRecord, JobRecord
from backend.app.services.storage import storage_service


logger = logging.getLogger(__name__)
AGENT_DATA_DIR = Path(__file__).resolve().parent.parent.parent.parent / "agent" / "data"
STATE_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "keiki_runtime_state.json"
DB_FILE = settings.db_file

_SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS households (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    phone TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    household_id TEXT NOT NULL,
    date TEXT NOT NULL,
    status TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tx_hh_date ON transactions(household_id, date DESC);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    household_id TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_doc_hh ON documents(household_id);
CREATE TABLE IF NOT EXISTS locked_periods (
    lock_key TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    household_id TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revoked_jtis (
    jti TEXT PRIMARY KEY,
    exp INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_usage (
    usage_key TEXT PRIMARY KEY,
    ai_scans INTEGER NOT NULL DEFAULT 0,
    ai_chats INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS otp_codes (
    otp_key TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS telegram_links (
    chat_id TEXT PRIMARY KEY,
    household_id TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tg_hh ON telegram_links(household_id);
"""


class MemoryRepo:
    """
    Production repository with:
    - Entity-level Google Cloud Firestore collections on Cloud Run (multi-instance safe, no split-brain dumps)
    - ACID row-level SQLite WAL persistence locally / single-VPS (automatic migration from legacy JSON state)
    - Durable storage for revoked session JTIs, household token_version, monthly AI quota counters, and OTP hashes
    """

    MAX_HOUSEHOLDS = 5000
    MAX_USERS = 5000
    MAX_DOCUMENTS = 5000
    MAX_TRANSACTIONS = 10000
    MAX_JOBS = 2000
    MAX_TRANSACTIONS_PER_HOUSEHOLD = 2500
    MAX_DOCUMENTS_PER_HOUSEHOLD = 1000

    COL_HOUSEHOLDS = "keiki_households"
    COL_USERS = "keiki_users"
    COL_TRANSACTIONS = "keiki_transactions"
    COL_DOCUMENTS = "keiki_documents"
    COL_LOCKED_PERIODS = "keiki_locked_periods"
    COL_JOBS = "keiki_jobs"
    COL_REVOKED_JTIS = "keiki_revoked_jtis"
    COL_AI_USAGE = "keiki_ai_usage"
    COL_OTP_CODES = "keiki_otp_codes"
    COL_TELEGRAM_LINKS = "keiki_telegram_links"

    def __init__(
        self,
        persist: bool = True,
        state_file: Path | None = None,
        db_file: Path | None = None,
    ) -> None:
        self.documents: dict[str, DocumentRecord] = {}
        self.transactions: dict[str, Transaction] = {}
        self.jobs: dict[str, JobRecord] = {}
        self.price_points: list[PricePoint] = []
        self.tax_codes: dict[str, TaxCodeInfo] = {}
        self.households: dict[str, dict[str, str]] = {}
        self.users: dict[str, dict[str, str]] = {}
        self.locked_periods: dict[str, dict[str, str]] = {}
        self.revoked_jtis: dict[str, int] = {}
        self.ai_usage: dict[str, dict[str, int]] = {}
        self.otp_codes: dict[str, dict[str, Any]] = {}
        self.telegram_links: dict[str, dict[str, Any]] = {}
        self.household_info: dict[str, str] = {}

        self._persistence_enabled: bool = persist
        self._state_file: Path = state_file or STATE_FILE
        self._db_file: Path = db_file or (
            state_file.with_suffix(".db") if state_file is not None else DB_FILE
        )
        self._sqlite_initialized_path: Path | None = None
        self._sqlite_synced_mtime: tuple[int, int, int, int] = (0, 0, 0, 0)
        self._sqlite_known_revoked_jtis: int = 0
        self._lock = threading.RLock()
        self._last_tx_chunks: int = 0
        self._last_doc_chunks: int = 0
        self._tx_cache_evicted: bool = False
        self._fs_jti_ok_cache: dict[str, float] = {}
        self._fs_ver_cache: dict[str, tuple[int, float]] = {}
        self._firestore_db: Any = None
        if persist and os.environ.get("GCP_PROJECT", "").strip():
            try:
                from google.cloud import firestore

                self._firestore_db = firestore.Client(project=os.environ.get("GCP_PROJECT", "").strip())
            except Exception as exc:
                logger.warning("Firestore client initialization warning: %s", exc)
                self._firestore_db = None

        self._load_reference_data()
        self._load_initial_state()

    @property
    def _entity_firestore(self) -> bool:
        """True when backed by real Google Cloud Firestore (or a mock supporting `.batch()`)."""
        return bool(self._firestore_db is not None and hasattr(self._firestore_db, "batch"))

    # ------------------------------------------------------------------
    # SQLite WAL low-level helpers
    # ------------------------------------------------------------------

    def _open_sqlite(self, initialize: bool = True) -> sqlite3.Connection:
        with self._lock:
            self._db_file.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self._db_file), timeout=15.0)
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            if initialize and self._sqlite_initialized_path != self._db_file:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.executescript(_SQLITE_SCHEMA)
                conn.commit()
                self._sqlite_initialized_path = self._db_file
            return conn

    def _current_sqlite_mtime(self) -> tuple[int, int, int, int]:
        try:
            db_st = self._db_file.stat() if self._db_file.exists() else None
            wal_path = Path(f"{self._db_file}-wal")
            wal_st = wal_path.stat() if wal_path.exists() else None
            return (
                db_st.st_mtime_ns if db_st else 0,
                db_st.st_size if db_st else 0,
                wal_st.st_mtime_ns if wal_st else 0,
                wal_st.st_size if wal_st else 0,
            )
        except OSError:
            return (0, 0, 0, 0)

    def _sqlite_execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        if not self._persistence_enabled or self._firestore_db is not None:
            return
        with self._lock:
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                conn.execute(sql, params)
                conn.commit()
                self._sqlite_synced_mtime = self._current_sqlite_mtime()
            except Exception as exc:
                logger.warning("SQLite write warning: %s", exc)
            finally:
                if conn is not None:
                    conn.close()

    def _load_from_sqlite(self) -> bool:
        if not self._db_file.exists():
            return False
        conn: sqlite3.Connection | None = None
        try:
            conn = self._open_sqlite(initialize=True)
            now = int(time.time())

            for (raw,) in conn.execute("SELECT data FROM households"):
                try:
                    hh = json.loads(raw)
                    hid = str(hh.get("id") or "")
                    if hid:
                        self.households[hid] = hh
                        self._sync_token_version_from_dict(hid, hh)
                except Exception as row_exc:
                    logger.warning("SQLite skipped corrupt household row: %s", row_exc)

            for (phone, raw) in conn.execute("SELECT phone, data FROM users"):
                try:
                    usr = json.loads(raw)
                    self.users[str(phone)] = usr
                    hid_str = str(usr.get("household_id") or "")
                    if hid_str:
                        self._sync_token_version_from_dict(hid_str, usr)
                except Exception as row_exc:
                    logger.warning("SQLite skipped corrupt user row: %s", row_exc)

            for (doc_id, raw) in conn.execute("SELECT id, data FROM documents"):
                try:
                    self.documents[str(doc_id)] = DocumentRecord.model_validate(json.loads(raw))
                except Exception as row_exc:
                    logger.warning("SQLite skipped corrupt document row %s: %s", doc_id, row_exc)

            for (tx_id, raw) in conn.execute("SELECT id, data FROM transactions"):
                try:
                    self.transactions[str(tx_id)] = Transaction.model_validate(json.loads(raw))
                except Exception as row_exc:
                    logger.warning("SQLite skipped corrupt transaction row %s: %s", tx_id, row_exc)

            for (lock_key, raw) in conn.execute("SELECT lock_key, data FROM locked_periods"):
                try:
                    self.locked_periods[str(lock_key)] = json.loads(raw)
                except Exception as row_exc:
                    logger.warning("SQLite skipped corrupt lock row %s: %s", lock_key, row_exc)

            for (job_id, raw) in conn.execute("SELECT id, data FROM jobs"):
                try:
                    self.jobs[str(job_id)] = JobRecord.model_validate(json.loads(raw))
                except Exception as row_exc:
                    logger.warning("SQLite skipped corrupt job row %s: %s", job_id, row_exc)

            for (jti, exp) in conn.execute("SELECT jti, exp FROM revoked_jtis WHERE exp >= ?", (now,)):
                self.revoked_jtis[str(jti)] = int(exp)

            for (usage_key, scans, chats) in conn.execute("SELECT usage_key, ai_scans, ai_chats FROM ai_usage"):
                self.ai_usage[str(usage_key)] = {"ai_scans": int(scans), "ai_chats": int(chats)}

            for (otp_key, raw) in conn.execute("SELECT otp_key, data FROM otp_codes"):
                try:
                    rec = json.loads(raw)
                    if int(rec.get("expires_at", 0)) >= now:
                        self.otp_codes[str(otp_key)] = rec
                except Exception:
                    pass

            for (chat_id, raw) in conn.execute("SELECT chat_id, data FROM telegram_links"):
                try:
                    self.telegram_links[str(chat_id)] = json.loads(raw)
                except Exception:
                    pass

            # Prune expired rows opportunistically on startup
            conn.execute("DELETE FROM revoked_jtis WHERE exp < ?", (now,))
            conn.commit()
            self._sqlite_known_revoked_jtis = len(self.revoked_jtis)
            self._sqlite_synced_mtime = self._current_sqlite_mtime()
            return True
        except Exception as exc:
            logger.warning("SQLite load warning: %s", exc)
            return False
        finally:
            if conn is not None:
                conn.close()

    def _migrate_loaded_state_to_sqlite(self) -> None:
        if not self._persistence_enabled or self._firestore_db is not None:
            return
        if not (self.households or self.users or self.documents or self.transactions or self.locked_periods):
            return
        conn: sqlite3.Connection | None = None
        try:
            conn = self._open_sqlite(initialize=True)
            with conn:
                for hid, hh in self.households.items():
                    conn.execute(
                        "INSERT OR REPLACE INTO households (id, data) VALUES (?, ?)",
                        (hid, json.dumps(hh, ensure_ascii=False)),
                    )
                for phone, usr in self.users.items():
                    conn.execute(
                        "INSERT OR REPLACE INTO users (phone, data) VALUES (?, ?)",
                        (phone, json.dumps(usr, ensure_ascii=False)),
                    )
                for doc_id, doc in self.documents.items():
                    conn.execute(
                        "INSERT OR REPLACE INTO documents (id, household_id, data) VALUES (?, ?, ?)",
                        (doc_id, doc.household_id, json.dumps(doc.model_dump(), ensure_ascii=False)),
                    )
                for tx_id, tx in self.transactions.items():
                    conn.execute(
                        "INSERT OR REPLACE INTO transactions (id, household_id, date, status, data) VALUES (?, ?, ?, ?, ?)",
                        (tx_id, tx.household_id, tx.date, tx.status, json.dumps(tx.model_dump(), ensure_ascii=False)),
                    )
                for lk, info in self.locked_periods.items():
                    conn.execute(
                        "INSERT OR REPLACE INTO locked_periods (lock_key, data) VALUES (?, ?)",
                        (lk, json.dumps(info, ensure_ascii=False)),
                    )
            logger.info("Migrated legacy JSON state into SQLite WAL database at %s", self._db_file)
        except Exception as exc:
            logger.warning("Legacy JSON -> SQLite migration warning: %s", exc)
        finally:
            if conn is not None:
                conn.close()

    # ------------------------------------------------------------------
    # Entity-level Firestore helpers (multi-instance Cloud Run safe)
    # ------------------------------------------------------------------

    def _fs_set(self, collection: str, doc_id: str, payload: dict[str, Any]) -> None:
        if not self._entity_firestore:
            return
        try:
            self._firestore_db.collection(collection).document(doc_id).set(payload)
        except Exception as exc:
            logger.warning("Firestore write warning (%s/%s): %s", collection, doc_id, exc)

    def _fs_get(self, collection: str, doc_id: str) -> dict[str, Any] | None:
        if not self._entity_firestore:
            return None
        try:
            snap = self._firestore_db.collection(collection).document(doc_id).get()
            if snap and getattr(snap, "exists", False):
                return snap.to_dict() or {}
        except Exception as exc:
            logger.warning("Firestore read warning (%s/%s): %s", collection, doc_id, exc)
        return None

    def _fs_delete(self, collection: str, doc_id: str) -> None:
        if not self._entity_firestore:
            return
        try:
            doc_ref = self._firestore_db.collection(collection).document(doc_id)
            del_fn = getattr(doc_ref, "delete", None)
            if callable(del_fn):
                del_fn()
        except Exception as exc:
            logger.warning("Firestore delete warning (%s/%s): %s", collection, doc_id, exc)

    def _fs_query_eq(self, collection: str, field: str, value: Any) -> list[dict[str, Any]] | None:
        if not self._entity_firestore:
            return None
        try:
            col = self._firestore_db.collection(collection)
            try:
                from google.cloud.firestore_v1.base_query import FieldFilter

                query = col.where(filter=FieldFilter(field, "==", value))
            except (ImportError, TypeError):
                query = col.where(field, "==", value)
            results: list[dict[str, Any]] = []
            for snap in query.stream():
                data = snap.to_dict() if hasattr(snap, "to_dict") else None
                if isinstance(data, dict):
                    results.append(data)
            return results
        except Exception as exc:
            logger.warning("Firestore query warning (%s where %s==...): %s", collection, field, exc)
            return None

    def _sync_household_transactions_from_firestore(self, household_id: str) -> None:
        if not self._entity_firestore or not household_id:
            return
        rows = self._fs_query_eq(self.COL_TRANSACTIONS, "household_id", household_id)
        if rows is None:
            return
        with self._lock:
            stale_ids = [k for k, t in self.transactions.items() if t.household_id == household_id]
            for sid in stale_ids:
                self.transactions.pop(sid, None)
            for row in rows:
                try:
                    tx = Transaction.model_validate(row)
                    self.transactions[tx.id] = tx
                except Exception:
                    pass

    def _sync_household_documents_from_firestore(self, household_id: str) -> None:
        if not self._entity_firestore or not household_id:
            return
        rows = self._fs_query_eq(self.COL_DOCUMENTS, "household_id", household_id)
        if rows is None:
            return
        with self._lock:
            stale_ids = [k for k, d in self.documents.items() if d.household_id == household_id]
            for sid in stale_ids:
                self.documents.pop(sid, None)
            for row in rows:
                try:
                    doc = DocumentRecord.model_validate(row)
                    self.documents[doc.id] = doc
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Reference data & startup loading
    # ------------------------------------------------------------------

    @staticmethod
    def _sync_token_version_from_dict(hid: str, data: dict[str, Any]) -> None:
        if hid and data.get("token_version"):
            try:
                ver = int(data["token_version"])
                if ver > get_household_token_version(hid):
                    set_household_token_version(hid, ver)
            except Exception:
                pass

    def _load_reference_data(self) -> None:
        self.documents.clear()
        self.transactions.clear()
        self.jobs.clear()
        self.price_points.clear()
        self.tax_codes.clear()
        self.households.clear()
        self.users.clear()
        self.locked_periods.clear()
        self.revoked_jtis.clear()
        self.ai_usage.clear()
        self.otp_codes.clear()
        self.telegram_links.clear()
        self.household_info.clear()

        tax_file = AGENT_DATA_DIR / "tax_codes.json"
        if tax_file.exists():
            for row in json.loads(tax_file.read_text(encoding="utf-8")):
                info = TaxCodeInfo.model_validate(row)
                self.tax_codes[info.tax_code] = info

        price_file = AGENT_DATA_DIR / "price_history.json"
        if price_file.exists():
            for row in json.loads(price_file.read_text(encoding="utf-8")):
                self.price_points.append(PricePoint.model_validate(row))

    def _load_initial_state(self) -> None:
        if not self._persistence_enabled:
            return
        if self._entity_firestore:
            # Entity-level Firestore loads on demand per household/entity for multi-instance freshness.
            return
        if self._firestore_db is not None:
            self._load_snapshot()
            return
        if self._db_file.exists():
            self._load_from_sqlite()
            return
        if self._state_file.exists():
            self._load_snapshot()
            self._migrate_loaded_state_to_sqlite()

    def _load_snapshot(self) -> None:
        """Legacy snapshot loader (preserved for JSON migration and chunked-snapshot Firestore compatibility)."""
        if not self._persistence_enabled:
            return
        if self._firestore_db is not None and not self._entity_firestore:
            try:
                col = self._firestore_db.collection("keiki_state")
                doc_snap = col.document("runtime_snapshot").get()
                if doc_snap.exists:
                    payload = doc_snap.to_dict() or {}
                    if not payload.get("split_mode"):
                        self._apply_snapshot_payload(payload)
                        return
                meta_snap = col.document("meta_snapshot").get()
                if meta_snap.exists:
                    meta_payload = meta_snap.to_dict() or {}
                    if meta_payload.get("split_mode"):
                        tx_cnt = int(meta_payload.get("tx_chunk_count", 0))
                        doc_cnt = int(meta_payload.get("doc_chunk_count", 0))
                        self._last_tx_chunks = tx_cnt
                        self._last_doc_chunks = doc_cnt
                        txs_merged: dict[str, Any] = {}
                        for idx in range(tx_cnt):
                            c_snap = col.document(f"tx_chunk_{idx}").get()
                            if c_snap.exists:
                                txs_merged.update((c_snap.to_dict() or {}).get("items") or {})
                        docs_merged: dict[str, Any] = {}
                        for idx in range(doc_cnt):
                            c_snap = col.document(f"doc_chunk_{idx}").get()
                            if c_snap.exists:
                                docs_merged.update((c_snap.to_dict() or {}).get("items") or {})
                        full_payload = {
                            "households": meta_payload.get("households") or {},
                            "users": meta_payload.get("users") or {},
                            "locked_periods": meta_payload.get("locked_periods") or {},
                            "transactions": txs_merged,
                            "documents": docs_merged,
                        }
                        self._apply_snapshot_payload(full_payload)
                        return
            except Exception as exc:
                logger.warning("Firestore snapshot load warning: %s", exc)
        if not self._state_file.exists():
            return
        try:
            payload = json.loads(self._state_file.read_text(encoding="utf-8"))
            self._apply_snapshot_payload(payload)
        except Exception as exc:
            logger.warning("Local state file load warning: %s", exc)

    def _apply_snapshot_payload(self, payload: dict[str, Any]) -> None:
        for hid, hh in (payload.get("households") or {}).items():
            hh_dict = dict(hh)
            self.households[str(hid)] = hh_dict
            self._sync_token_version_from_dict(str(hid), hh_dict)
        for phone, usr in (payload.get("users") or {}).items():
            usr_dict = dict(usr)
            self.users[str(phone)] = usr_dict
            hid_str = str(usr_dict.get("household_id") or "")
            if hid_str:
                self._sync_token_version_from_dict(hid_str, usr_dict)
        for doc_id, doc_raw in (payload.get("documents") or {}).items():
            self.documents[str(doc_id)] = DocumentRecord.model_validate(doc_raw)
        for tx_id, tx_raw in (payload.get("transactions") or {}).items():
            self.transactions[str(tx_id)] = Transaction.model_validate(tx_raw)
        for lock_key, lock_info in (payload.get("locked_periods") or {}).items():
            self.locked_periods[str(lock_key)] = dict(lock_info)

    @staticmethod
    def _chunk_dict_by_bytes(data_dict: dict[str, Any], max_bytes: int = 650_000) -> list[dict[str, Any]]:
        chunks: list[dict[str, Any]] = []
        current: dict[str, Any] = {}
        current_bytes = 2
        for k, v in data_dict.items():
            entry_bytes = len(json.dumps({k: v}, ensure_ascii=False).encode("utf-8"))
            if current and current_bytes + entry_bytes > max_bytes:
                chunks.append(current)
                current = {}
                current_bytes = 2
            current[k] = v
            current_bytes += entry_bytes
        if current:
            chunks.append(current)
        return chunks

    def _save_snapshot(self) -> None:
        """Legacy snapshot saver (used only for chunked-snapshot Firestore fallback / explicit snapshots)."""
        if not self._persistence_enabled:
            return
        with self._lock:
            households_snap = {
                hid: (
                    {**hh, "token_version": str(get_household_token_version(hid))}
                    if get_household_token_version(hid) > 1 or "token_version" in hh
                    else dict(hh)
                )
                for hid, hh in self.households.items()
            }
            users_snap = {}
            for phone, usr in self.users.items():
                u_copy = dict(usr)
                hid_str = str(u_copy.get("household_id") or "")
                if hid_str and (get_household_token_version(hid_str) > 1 or "token_version" in u_copy):
                    u_copy["token_version"] = str(
                        max(int(u_copy.get("token_version") or 1), get_household_token_version(hid_str))
                    )
                users_snap[phone] = u_copy

            docs_snap = {k: v.model_dump() for k, v in self.documents.items()}
            txs_snap = {k: v.model_dump() for k, v in self.transactions.items()}
            payload = {
                "households": households_snap,
                "users": users_snap,
                "documents": docs_snap,
                "transactions": txs_snap,
                "locked_periods": self.locked_periods,
            }
            serialized = json.dumps(payload, ensure_ascii=False)
            if self._firestore_db is not None and not self._entity_firestore:
                try:
                    col = self._firestore_db.collection("keiki_state")
                    if len(serialized.encode("utf-8")) < 950_000:
                        col.document("runtime_snapshot").set(payload)
                        for idx in range(self._last_tx_chunks):
                            del_fn = getattr(col.document(f"tx_chunk_{idx}"), "delete", None)
                            if callable(del_fn):
                                del_fn()
                        for idx in range(self._last_doc_chunks):
                            del_fn = getattr(col.document(f"doc_chunk_{idx}"), "delete", None)
                            if callable(del_fn):
                                del_fn()
                        self._last_tx_chunks = 0
                        self._last_doc_chunks = 0
                    else:
                        tx_chunks = self._chunk_dict_by_bytes(txs_snap)
                        doc_chunks = self._chunk_dict_by_bytes(docs_snap)
                        for idx, chunk in enumerate(tx_chunks):
                            col.document(f"tx_chunk_{idx}").set({"items": chunk})
                        for idx in range(len(tx_chunks), self._last_tx_chunks):
                            del_fn = getattr(col.document(f"tx_chunk_{idx}"), "delete", None)
                            if callable(del_fn):
                                del_fn()
                        for idx, chunk in enumerate(doc_chunks):
                            col.document(f"doc_chunk_{idx}").set({"items": chunk})
                        for idx in range(len(doc_chunks), self._last_doc_chunks):
                            del_fn = getattr(col.document(f"doc_chunk_{idx}"), "delete", None)
                            if callable(del_fn):
                                del_fn()
                        self._last_tx_chunks = len(tx_chunks)
                        self._last_doc_chunks = len(doc_chunks)
                        col.document("meta_snapshot").set(
                            {
                                "split_mode": True,
                                "tx_chunk_count": len(tx_chunks),
                                "doc_chunk_count": len(doc_chunks),
                                "households": households_snap,
                                "users": users_snap,
                                "locked_periods": self.locked_periods,
                            }
                        )
                        col.document("runtime_snapshot").set({"split_mode": True, "meta_doc": "meta_snapshot"})
                except Exception as exc:
                    logger.warning("Firestore snapshot save warning: %s", exc)
            try:
                self._state_file.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = self._state_file.with_name(f"{self._state_file.name}.{uuid.uuid4().hex[:8]}.tmp")
                tmp_path.write_text(serialized, encoding="utf-8")
                os.replace(tmp_path, self._state_file)
            except Exception as exc:
                logger.warning("Local state file save warning: %s", exc)

    def reset_to_seed(self) -> None:
        """Reset all runtime state and reload only reference catalogs."""
        with self._lock:
            self._load_reference_data()
            self._last_tx_chunks = 0
            self._last_doc_chunks = 0
            self._tx_cache_evicted = False
            self._sqlite_initialized_path = None
            self._sqlite_synced_mtime = (0, 0, 0, 0)
            self._sqlite_known_revoked_jtis = 0
            self._fs_jti_ok_cache.clear()
            self._fs_ver_cache.clear()
            for target in (
                self._state_file,
                self._db_file,
                Path(f"{self._db_file}-wal"),
                Path(f"{self._db_file}-shm"),
            ):
                try:
                    if target.exists():
                        target.unlink()
                except Exception as exc:
                    logger.warning("State file cleanup warning (%s): %s", target.name, exc)

    @staticmethod
    def _evict_oldest_if_full(store: dict, max_items: int, protected_keys: set[str] | None = None) -> list[tuple[str, Any]]:
        evicted: list[tuple[str, Any]] = []
        if len(store) < max_items:
            return evicted
        for k in list(store.keys()):
            if protected_keys and k in protected_keys:
                continue
            val = store.pop(k, None)
            if val is not None:
                evicted.append((k, val))
            if len(store) < max_items:
                break
        return evicted

    def _active_household_ids(self) -> set[str]:
        active = {t.household_id for t in self.transactions.values() if t.household_id}
        for lk in self.locked_periods:
            if ":" in lk:
                active.add(lk.split(":", 1)[0])
        return active

    # ------------------------------------------------------------------
    # Households & Users
    # ------------------------------------------------------------------

    def save_household(self, household_id: str, info: dict[str, str]) -> dict[str, str]:
        with self._lock:
            evicted: list[tuple[str, Any]] = []
            if household_id not in self.households:
                evicted = self._evict_oldest_if_full(
                    self.households,
                    self.MAX_HOUSEHOLDS,
                    protected_keys=self._active_household_ids(),
                )
            clean = dict(info)
            clean.setdefault("id", household_id)
            clean.setdefault("business_sector", "Thương mại & Dịch vụ tổng hợp")
            clean.setdefault("revenue_tier", "500m_to_3b")
            clean.setdefault("tax_method", "percentage_revenue")
            clean.setdefault("plan", "free")
            ver = max(int(clean.get("token_version") or 1), get_household_token_version(household_id))
            if ver > 1 or "token_version" in clean:
                clean["token_version"] = str(ver)
            self.households[household_id] = clean

            if self._entity_firestore:
                self._fs_set(self.COL_HOUSEHOLDS, household_id, clean)
            elif self._firestore_db is not None:
                self._save_snapshot()
            elif self._persistence_enabled:
                self._sqlite_execute(
                    "INSERT OR REPLACE INTO households (id, data) VALUES (?, ?)",
                    (household_id, json.dumps(clean, ensure_ascii=False)),
                )
            return self.households[household_id]

    def get_household(self, household_id: str) -> dict[str, str]:
        if self._entity_firestore and household_id:
            remote = self._fs_get(self.COL_HOUSEHOLDS, household_id)
            if remote is not None:
                clean = dict(remote)
                self._sync_token_version_from_dict(household_id, clean)
                with self._lock:
                    self.households[household_id] = clean
                return dict(clean)
        with self._lock:
            cached = self.households.get(household_id)
            if cached is not None:
                return dict(cached)
        if self._persistence_enabled and self._firestore_db is None and household_id and self._db_file.exists():
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute("SELECT data FROM households WHERE id = ?", (household_id,)).fetchone()
                if row:
                    clean = json.loads(row[0])
                    self._sync_token_version_from_dict(household_id, clean)
                    with self._lock:
                        self.households[household_id] = clean
                    return dict(clean)
            except Exception as exc:
                logger.warning("SQLite get_household warning: %s", exc)
            finally:
                if conn is not None:
                    conn.close()
        return dict(self.household_info)

    def save_user(self, phone: str, user_record: dict[str, str]) -> dict[str, str]:
        with self._lock:
            evicted: list[tuple[str, Any]] = []
            if phone not in self.users:
                active_hids = self._active_household_ids()
                protected_phones = {
                    p for p, u in self.users.items() if u.get("household_id") in active_hids
                }
                evicted = self._evict_oldest_if_full(
                    self.users,
                    self.MAX_USERS,
                    protected_keys=protected_phones,
                )
            u_copy = dict(user_record)
            hid_str = str(u_copy.get("household_id") or "")
            if hid_str:
                ver = max(int(u_copy.get("token_version") or 1), get_household_token_version(hid_str))
                if ver > 1 or "token_version" in u_copy:
                    u_copy["token_version"] = str(ver)
                # Keep matching household token_version synchronized across instances
                if hid_str in self.households and ver > int(self.households[hid_str].get("token_version") or 1):
                    self.households[hid_str]["token_version"] = str(ver)
                    if self._entity_firestore:
                        self._fs_set(self.COL_HOUSEHOLDS, hid_str, self.households[hid_str])
                    elif self._firestore_db is None and self._persistence_enabled:
                        self._sqlite_execute(
                            "INSERT OR REPLACE INTO households (id, data) VALUES (?, ?)",
                            (hid_str, json.dumps(self.households[hid_str], ensure_ascii=False)),
                        )
            self.users[phone] = u_copy

            if self._entity_firestore:
                self._fs_set(self.COL_USERS, phone, u_copy)
            elif self._firestore_db is not None:
                self._save_snapshot()
            elif self._persistence_enabled:
                self._sqlite_execute(
                    "INSERT OR REPLACE INTO users (phone, data) VALUES (?, ?)",
                    (phone, json.dumps(u_copy, ensure_ascii=False)),
                )
            return self.users[phone]

    def get_user_by_phone(self, phone: str) -> dict[str, str] | None:
        if self._entity_firestore and phone:
            remote = self._fs_get(self.COL_USERS, phone)
            if remote is not None:
                clean = dict(remote)
                hid_str = str(clean.get("household_id") or "")
                if hid_str:
                    self._sync_token_version_from_dict(hid_str, clean)
                self.users[phone] = clean
                return clean
        cached = self.users.get(phone)
        if cached is not None:
            return cached
        if self._persistence_enabled and self._firestore_db is None and phone and self._db_file.exists():
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute("SELECT data FROM users WHERE phone = ?", (phone,)).fetchone()
                if row:
                    clean = {k: str(v) for k, v in json.loads(row[0]).items() if v is not None}
                    hid_str = str(clean.get("household_id") or "")
                    if hid_str:
                        self._sync_token_version_from_dict(hid_str, clean)
                    self.users[phone] = clean
                    return clean
            except Exception as exc:
                logger.warning("SQLite get_user_by_phone warning: %s", exc)
            finally:
                if conn is not None:
                    conn.close()
        return None

    def get_user_by_household(self, household_id: str) -> dict[str, str] | None:
        hid = (household_id or "").strip()
        if not hid:
            return None
        for u in self.users.values():
            if u.get("household_id") == hid:
                return dict(u)
        if self._entity_firestore:
            rows = self._fs_query_eq(self.COL_USERS, "household_id", hid)
            if rows:
                usr = {k: str(v) for k, v in rows[0].items() if v is not None}
                ph = usr.get("phone", "")
                if ph:
                    self.users[ph] = usr
                return dict(usr)
            return None
        if self._persistence_enabled and self._firestore_db is None and self._db_file.exists():
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                for (ph, raw) in conn.execute("SELECT phone, data FROM users"):
                    usr = json.loads(raw)
                    if str(usr.get("household_id") or "") == hid:
                        clean = {k: str(v) for k, v in usr.items() if v is not None}
                        self.users[str(ph)] = clean
                        return dict(clean)
            except Exception as exc:
                logger.warning("SQLite get_user_by_household warning: %s", exc)
            finally:
                if conn is not None:
                    conn.close()
        return None

    # ------------------------------------------------------------------
    # Durable Session Security (Revoked JTIs & Token Versions)
    # ------------------------------------------------------------------

    def save_revoked_jti(self, jti: str, exp: int) -> None:
        if not jti:
            return
        now = int(time.time())
        with self._lock:
            if len(self.revoked_jtis) > 5000:
                for k in [rk for rk, rexp in self.revoked_jtis.items() if rexp < now]:
                    self.revoked_jtis.pop(k, None)
            self.revoked_jtis[jti] = int(exp)
            self._sqlite_known_revoked_jtis = max(self._sqlite_known_revoked_jtis, len(self.revoked_jtis))
            self._fs_jti_ok_cache.pop(jti, None)
            if self._entity_firestore:
                self._fs_set(self.COL_REVOKED_JTIS, jti, {"jti": jti, "exp": int(exp)})
            elif self._firestore_db is None and self._persistence_enabled:
                self._sqlite_execute(
                    "INSERT OR REPLACE INTO revoked_jtis (jti, exp) VALUES (?, ?)",
                    (jti, int(exp)),
                )

    def is_jti_revoked(self, jti: str) -> bool:
        if not jti:
            return False
        now = int(time.time())
        with self._lock:
            cached_exp = self.revoked_jtis.get(jti)
            if cached_exp is not None:
                if cached_exp >= now:
                    return True
                self.revoked_jtis.pop(jti, None)
        if self._entity_firestore:
            in_prod = not os.environ.get("PYTEST_CURRENT_TEST", "").strip()
            mono_now = time.monotonic()
            if in_prod and self._fs_jti_ok_cache.get(jti, 0.0) > mono_now:
                return False
            doc = self._fs_get(self.COL_REVOKED_JTIS, jti)
            if doc and int(doc.get("exp", 0)) >= now:
                with self._lock:
                    self.revoked_jtis[jti] = int(doc["exp"])
                return True
            if in_prod:
                if len(self._fs_jti_ok_cache) > 5000:
                    self._fs_jti_ok_cache.clear()
                self._fs_jti_ok_cache[jti] = mono_now + 3.0
            return False
        if self._persistence_enabled and self._firestore_db is None and self._db_file.exists():
            # Skip opening SQLite on every request only when RAM cache is intact and DB/WAL hasn't changed on disk
            disk_mtime = self._current_sqlite_mtime()
            if (
                disk_mtime == self._sqlite_synced_mtime
                and self._sqlite_synced_mtime != (0, 0, 0, 0)
                and len(self.revoked_jtis) >= self._sqlite_known_revoked_jtis
            ):
                return False
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute("SELECT exp FROM revoked_jtis WHERE jti = ?", (jti,)).fetchone()
                if row and int(row[0]) >= now:
                    with self._lock:
                        self.revoked_jtis[jti] = int(row[0])
                    return True
            except Exception as exc:
                logger.warning("SQLite revoked_jtis lookup warning: %s", exc)
            finally:
                if conn is not None:
                    conn.close()
        return False

    def get_household_persisted_token_version(self, household_id: str) -> int:
        if not household_id:
            return 1
        best = 1
        with self._lock:
            hh = self.households.get(household_id)
            if hh and hh.get("token_version"):
                try:
                    best = max(best, int(hh["token_version"]))
                except Exception:
                    pass
        if self._entity_firestore:
            in_prod = not os.environ.get("PYTEST_CURRENT_TEST", "").strip()
            mono_now = time.monotonic()
            if in_prod:
                cached_ver = self._fs_ver_cache.get(household_id)
                if cached_ver and cached_ver[1] > mono_now:
                    return max(best, cached_ver[0])
            remote = self._fs_get(self.COL_HOUSEHOLDS, household_id)
            if remote and remote.get("token_version"):
                try:
                    best = max(best, int(remote["token_version"]))
                except Exception:
                    pass
            if in_prod:
                if len(self._fs_ver_cache) > 5000:
                    self._fs_ver_cache.clear()
                self._fs_ver_cache[household_id] = (best, mono_now + 3.0)
            return best
        if self._persistence_enabled and self._firestore_db is None and self._db_file.exists():
            disk_mtime = self._current_sqlite_mtime()
            if hh is not None and disk_mtime == self._sqlite_synced_mtime and self._sqlite_synced_mtime != (0, 0, 0, 0):
                return best
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute("SELECT data FROM households WHERE id = ?", (household_id,)).fetchone()
                if row:
                    data = json.loads(row[0])
                    if data.get("token_version"):
                        best = max(best, int(data["token_version"]))
            except Exception:
                pass
            finally:
                if conn is not None:
                    conn.close()
        return best

    # ------------------------------------------------------------------
    # Per-Household Monthly AI Quota
    # ------------------------------------------------------------------

    @staticmethod
    def _current_month() -> str:
        return vn_month_iso()

    def get_ai_usage(self, household_id: str, month: str | None = None) -> dict[str, int]:
        clean_month = self._extract_month(month) if month else self._current_month()
        key = f"{household_id}:{clean_month}"
        if self._entity_firestore and household_id:
            remote = self._fs_get(self.COL_AI_USAGE, key)
            if remote is not None:
                usage = {
                    "ai_scans": int(remote.get("ai_scans", 0)),
                    "ai_chats": int(remote.get("ai_chats", 0)),
                }
                self.ai_usage[key] = usage
                return dict(usage)
            return dict(self.ai_usage.get(key) or {"ai_scans": 0, "ai_chats": 0})
        if (
            self._persistence_enabled
            and self._firestore_db is None
            and key not in self.ai_usage
            and self._db_file.exists()
        ):
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute(
                    "SELECT ai_scans, ai_chats FROM ai_usage WHERE usage_key = ?", (key,)
                ).fetchone()
                if row:
                    self.ai_usage[key] = {"ai_scans": int(row[0]), "ai_chats": int(row[1])}
            except Exception:
                pass
            finally:
                if conn is not None:
                    conn.close()
        return dict(self.ai_usage.get(key) or {"ai_scans": 0, "ai_chats": 0})

    def get_quota_summary(self, household_id: str, month: str | None = None) -> dict[str, Any]:
        clean_month = self._extract_month(month) if month else self._current_month()
        hh = self.get_household(household_id) if household_id else {}
        plan = str((hh or {}).get("plan") or "free").strip().lower()
        if plan == "pro":
            scans_limit = settings.pro_monthly_ai_scans
            chats_limit = settings.pro_monthly_ai_chats
        else:
            plan = "free"
            scans_limit = settings.free_monthly_ai_scans
            chats_limit = settings.free_monthly_ai_chats

        usage = self.get_ai_usage(household_id, clean_month) if household_id else {"ai_scans": 0, "ai_chats": 0}
        used_scans = int(usage.get("ai_scans", 0))
        used_chats = int(usage.get("ai_chats", 0))
        return {
            "plan": plan,
            "month": clean_month,
            "ai_scans_used": used_scans,
            "ai_scans_limit": scans_limit,
            "ai_scans_remaining": max(0, scans_limit - used_scans),
            "ai_chats_used": used_chats,
            "ai_chats_limit": chats_limit,
            "ai_chats_remaining": max(0, chats_limit - used_chats),
            "enforced": settings.enforce_ai_quota,
        }

    def consume_ai_quota(
        self, household_id: str, kind: str, month: str | None = None
    ) -> tuple[bool, dict[str, Any]]:
        """Atomically check and increment per-household monthly AI usage ('scan' or 'chat')."""
        clean_month = self._extract_month(month) if month else self._current_month()
        key = f"{household_id}:{clean_month}"
        with self._lock:
            summary = self.get_quota_summary(household_id, clean_month)

            # Use a real Firestore transaction when available for multi-instance atomicity
            if self._entity_firestore and hasattr(self._firestore_db, "transaction"):
                try:
                    from google.cloud import firestore as _gcp_firestore

                    doc_ref = self._firestore_db.collection(self.COL_AI_USAGE).document(key)
                    txn = self._firestore_db.transaction()

                    @_gcp_firestore.transactional
                    def _txn_consume(tx_obj: Any) -> tuple[bool, int, int]:
                        snap = doc_ref.get(transaction=tx_obj)
                        cur = snap.to_dict() if getattr(snap, "exists", False) else {}
                        cur_scans = int((cur or {}).get("ai_scans", 0))
                        cur_chats = int((cur or {}).get("ai_chats", 0))
                        if kind == "scan":
                            if settings.enforce_ai_quota and cur_scans >= summary["ai_scans_limit"]:
                                return False, cur_scans, cur_chats
                            next_scans, next_chats = cur_scans + 1, cur_chats
                        else:
                            if settings.enforce_ai_quota and cur_chats >= summary["ai_chats_limit"]:
                                return False, cur_scans, cur_chats
                            next_scans, next_chats = cur_scans, cur_chats + 1
                        tx_obj.set(
                            doc_ref,
                            {
                                "household_id": household_id,
                                "month": clean_month,
                                "ai_scans": next_scans,
                                "ai_chats": next_chats,
                            },
                        )
                        return True, next_scans, next_chats

                    ok_tx, new_scans, new_chats = _txn_consume(txn)
                    self.ai_usage[key] = {"ai_scans": new_scans, "ai_chats": new_chats}
                    updated = {
                        **summary,
                        "ai_scans_used": new_scans,
                        "ai_scans_remaining": max(0, summary["ai_scans_limit"] - new_scans),
                        "ai_chats_used": new_chats,
                        "ai_chats_remaining": max(0, summary["ai_chats_limit"] - new_chats),
                    }
                    return ok_tx, updated
                except Exception as exc:
                    logger.warning("Firestore transactional quota fallback for %s: %s", key, exc)

            if kind == "scan":
                if settings.enforce_ai_quota and summary["ai_scans_used"] >= summary["ai_scans_limit"]:
                    return False, summary
                new_scans = summary["ai_scans_used"] + 1
                new_chats = summary["ai_chats_used"]
            else:
                if settings.enforce_ai_quota and summary["ai_chats_used"] >= summary["ai_chats_limit"]:
                    return False, summary
                new_scans = summary["ai_scans_used"]
                new_chats = summary["ai_chats_used"] + 1

            self.ai_usage[key] = {"ai_scans": new_scans, "ai_chats": new_chats}
            if self._entity_firestore:
                self._fs_set(
                    self.COL_AI_USAGE,
                    key,
                    {
                        "household_id": household_id,
                        "month": clean_month,
                        "ai_scans": new_scans,
                        "ai_chats": new_chats,
                    },
                )
            elif self._firestore_db is None and self._persistence_enabled:
                self._sqlite_execute(
                    """
                    INSERT INTO ai_usage (usage_key, ai_scans, ai_chats) VALUES (?, ?, ?)
                    ON CONFLICT(usage_key) DO UPDATE SET ai_scans = excluded.ai_scans, ai_chats = excluded.ai_chats
                    """,
                    (key, new_scans, new_chats),
                )

            updated = {
                **summary,
                "ai_scans_used": new_scans,
                "ai_scans_remaining": max(0, summary["ai_scans_limit"] - new_scans),
                "ai_chats_used": new_chats,
                "ai_chats_remaining": max(0, summary["ai_chats_limit"] - new_chats),
            }
            return True, updated

    # ------------------------------------------------------------------
    # OTP Persistence (Hashed OTP for Forgot Password / Phone Verification)
    # ------------------------------------------------------------------

    def save_otp(self, otp_key: str, record: dict[str, Any]) -> None:
        with self._lock:
            clean = dict(record)
            self.otp_codes[otp_key] = clean
            if self._entity_firestore:
                self._fs_set(self.COL_OTP_CODES, otp_key, clean)
            elif self._firestore_db is None and self._persistence_enabled:
                self._sqlite_execute(
                    "INSERT OR REPLACE INTO otp_codes (otp_key, data) VALUES (?, ?)",
                    (otp_key, json.dumps(clean, ensure_ascii=False)),
                )

    def get_otp(self, otp_key: str) -> dict[str, Any] | None:
        if self._entity_firestore:
            remote = self._fs_get(self.COL_OTP_CODES, otp_key)
            if remote is not None:
                self.otp_codes[otp_key] = dict(remote)
                return dict(remote)
            return None
        if otp_key in self.otp_codes:
            return dict(self.otp_codes[otp_key])
        if self._persistence_enabled and self._firestore_db is None and self._db_file.exists():
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute("SELECT data FROM otp_codes WHERE otp_key = ?", (otp_key,)).fetchone()
                if row:
                    rec = json.loads(row[0])
                    self.otp_codes[otp_key] = rec
                    return dict(rec)
            except Exception:
                pass
            finally:
                if conn is not None:
                    conn.close()
        return None

    def delete_otp(self, otp_key: str) -> None:
        with self._lock:
            self.otp_codes.pop(otp_key, None)
            if self._entity_firestore:
                self._fs_delete(self.COL_OTP_CODES, otp_key)
            elif self._firestore_db is None and self._persistence_enabled:
                self._sqlite_execute("DELETE FROM otp_codes WHERE otp_key = ?", (otp_key,))

    # ------------------------------------------------------------------
    # Telegram Bot Account Linking (chat_id <-> household_id)
    # ------------------------------------------------------------------

    def save_telegram_link(self, chat_id: str, record: dict[str, Any]) -> dict[str, Any]:
        clean_chat = str(chat_id).strip()
        hid = str(record.get("household_id") or "").strip()
        with self._lock:
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            clean = {
                "chat_id": clean_chat,
                "household_id": hid,
                "telegram_username": str(record.get("telegram_username") or "").strip(),
                "telegram_first_name": str(record.get("telegram_first_name") or "").strip(),
                "daily_summary_enabled": bool(record.get("daily_summary_enabled", True)),
                "last_summary_date": str(record.get("last_summary_date") or ""),
                "last_threshold_notified": str(record.get("last_threshold_notified") or ""),
                "linked_at": str(record.get("linked_at") or now_iso),
                "updated_at": now_iso,
            }
            self.telegram_links[clean_chat] = clean
            if self._entity_firestore:
                self._fs_set(self.COL_TELEGRAM_LINKS, clean_chat, clean)
            elif self._firestore_db is None and self._persistence_enabled:
                self._sqlite_execute(
                    "INSERT OR REPLACE INTO telegram_links (chat_id, household_id, data) VALUES (?, ?, ?)",
                    (clean_chat, hid, json.dumps(clean, ensure_ascii=False)),
                )
            return dict(clean)

    def get_telegram_link_by_chat(self, chat_id: str) -> dict[str, Any] | None:
        clean_chat = str(chat_id).strip()
        if not clean_chat:
            return None
        if self._entity_firestore:
            remote = self._fs_get(self.COL_TELEGRAM_LINKS, clean_chat)
            if remote is not None:
                self.telegram_links[clean_chat] = dict(remote)
                return dict(remote)
            self.telegram_links.pop(clean_chat, None)
            return None
        rec = self.telegram_links.get(clean_chat)
        if rec is not None:
            return dict(rec)
        if self._persistence_enabled and self._firestore_db is None and self._db_file.exists():
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute("SELECT data FROM telegram_links WHERE chat_id = ?", (clean_chat,)).fetchone()
                if row:
                    parsed = json.loads(row[0])
                    self.telegram_links[clean_chat] = parsed
                    return dict(parsed)
            except Exception:
                pass
            finally:
                if conn is not None:
                    conn.close()
        return None

    def get_telegram_link_by_household(self, household_id: str) -> dict[str, Any] | None:
        hid = str(household_id).strip()
        if not hid:
            return None
        if self._entity_firestore:
            rows = self._fs_query_eq(self.COL_TELEGRAM_LINKS, "household_id", hid)
            if rows:
                rec = dict(rows[0])
                cid = str(rec.get("chat_id") or "")
                if cid:
                    self.telegram_links[cid] = rec
                return rec
            return None
        for rec in self.telegram_links.values():
            if rec.get("household_id") == hid:
                return dict(rec)
        if self._persistence_enabled and self._firestore_db is None and self._db_file.exists():
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute("SELECT data FROM telegram_links WHERE household_id = ? LIMIT 1", (hid,)).fetchone()
                if row:
                    parsed = json.loads(row[0])
                    cid = str(parsed.get("chat_id") or "")
                    if cid:
                        self.telegram_links[cid] = parsed
                    return dict(parsed)
            except Exception:
                pass
            finally:
                if conn is not None:
                    conn.close()
        return None

    def list_telegram_links(self) -> list[dict[str, Any]]:
        if self._entity_firestore:
            try:
                col = self._firestore_db.collection(self.COL_TELEGRAM_LINKS)
                stream_fn = getattr(col, "stream", None)
                if callable(stream_fn):
                    results: list[dict[str, Any]] = []
                    fresh: dict[str, dict[str, Any]] = {}
                    for snap in stream_fn():
                        data = snap.to_dict() if hasattr(snap, "to_dict") else None
                        if isinstance(data, dict):
                            cid = str(data.get("chat_id") or "")
                            if cid:
                                fresh[cid] = dict(data)
                            results.append(dict(data))
                    with self._lock:
                        self.telegram_links.clear()
                        self.telegram_links.update(fresh)
                    return results
            except Exception as exc:
                logger.warning("Firestore list_telegram_links warning: %s", exc)
        with self._lock:
            return [dict(v) for v in self.telegram_links.values()]

    def delete_telegram_link(self, chat_id: str) -> bool:
        clean_chat = str(chat_id).strip()
        if not clean_chat:
            return False
        with self._lock:
            existed = self.telegram_links.pop(clean_chat, None) is not None
            if self._entity_firestore:
                self._fs_delete(self.COL_TELEGRAM_LINKS, clean_chat)
            elif self._firestore_db is None and self._persistence_enabled:
                self._sqlite_execute("DELETE FROM telegram_links WHERE chat_id = ?", (clean_chat,))
            return existed

    def delete_telegram_link_by_household(self, household_id: str) -> bool:
        hid = str(household_id).strip()
        if not hid:
            return False
        link = self.get_telegram_link_by_household(hid)
        if not link:
            return False
        return self.delete_telegram_link(str(link["chat_id"]))

    def create_telegram_link_code(
        self,
        household_id: str,
        owner: str = "",
        ttl_seconds: int = 600,
    ) -> dict[str, Any]:
        import secrets as _secrets

        code = _secrets.token_hex(4).upper()  # 8-char uppercase hex code
        now = int(time.time())
        rec = {
            "code": code,
            "household_id": str(household_id).strip(),
            "owner": str(owner or "").strip(),
            "created_at": now,
            "expires_at": now + max(60, int(ttl_seconds)),
        }
        self.save_otp(f"tglink:{code}", rec)
        return rec

    def consume_telegram_link_code(self, code: str) -> dict[str, Any] | None:
        clean = (code or "").strip().upper()
        if not clean:
            return None
        key = f"tglink:{clean}"
        with self._lock:
            rec = self.get_otp(key)
            if not rec:
                return None
            self.delete_otp(key)
        if int(rec.get("expires_at", 0)) < int(time.time()):
            return None
        return rec

    # ------------------------------------------------------------------
    # Period Locks
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_month(date_or_month: str) -> str:
        clean = (date_or_month or "").strip()
        return clean[:7] if len(clean) >= 7 else clean

    def is_period_locked(self, household_id: str, date_or_month: str) -> bool:
        return self.get_period_lock(household_id, date_or_month) is not None

    def get_period_lock(self, household_id: str, month: str) -> dict[str, str] | None:
        clean_month = self._extract_month(month)
        if not clean_month:
            return None
        key = f"{household_id}:{clean_month}"
        if self._entity_firestore:
            remote = self._fs_get(self.COL_LOCKED_PERIODS, key)
            if remote is not None:
                self.locked_periods[key] = dict(remote)
                return dict(remote)
            self.locked_periods.pop(key, None)
            return None
        return self.locked_periods.get(key)

    def list_household_locks(self, household_id: str) -> dict[str, dict[str, Any]]:
        hid = str(household_id or "").strip()
        if not hid:
            return {}
        if self._entity_firestore:
            rows = self._fs_query_eq(self.COL_LOCKED_PERIODS, "household_id", hid)
            if rows is not None:
                result: dict[str, dict[str, Any]] = {}
                with self._lock:
                    for old_k in [k for k in self.locked_periods if k.startswith(f"{hid}:")]:
                        self.locked_periods.pop(old_k, None)
                    for row in rows:
                        m = str(row.get("month") or "").strip()
                        if m:
                            key = f"{hid}:{m}"
                            self.locked_periods[key] = dict(row)
                            result[key] = dict(row)
                return result
        with self._lock:
            return {
                k: dict(v)
                for k, v in self.locked_periods.items()
                if k.startswith(f"{hid}:")
            }

    list_locked_periods = list_household_locks

    def set_period_lock(
        self,
        household_id: str,
        month: str,
        locked: bool,
        actor: str = "Chủ hộ",
    ) -> dict[str, Any]:
        clean_month = self._extract_month(month)
        key = f"{household_id}:{clean_month}"
        with self._lock:
            if locked:
                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                info = {
                    "household_id": household_id,
                    "month": clean_month,
                    "locked_at": now_iso,
                    "locked_by": actor,
                }
                self.locked_periods[key] = info
                if self._entity_firestore:
                    self._fs_set(self.COL_LOCKED_PERIODS, key, info)
                elif self._firestore_db is not None:
                    self._save_snapshot()
                elif self._persistence_enabled:
                    self._sqlite_execute(
                        "INSERT OR REPLACE INTO locked_periods (lock_key, data) VALUES (?, ?)",
                        (key, json.dumps(info, ensure_ascii=False)),
                    )
                return {"month": clean_month, "locked": True, **info}

            self.locked_periods.pop(key, None)
            if self._entity_firestore:
                self._fs_delete(self.COL_LOCKED_PERIODS, key)
            elif self._firestore_db is not None:
                self._save_snapshot()
            elif self._persistence_enabled:
                self._sqlite_execute("DELETE FROM locked_periods WHERE lock_key = ?", (key,))
            return {"month": clean_month, "locked": False, "locked_at": None, "locked_by": None}

    @staticmethod
    def _tokens_match(query_norm: str, candidate_norm: str, min_ratio: float = 0.6) -> bool:
        if not query_norm or not candidate_norm:
            return False
        if query_norm == candidate_norm:
            return True
        ws_a = set(query_norm.split())
        ws_b = set(candidate_norm.split())
        if not ws_a or not ws_b:
            return False
        smaller, larger = (ws_a, ws_b) if len(ws_a) <= len(ws_b) else (ws_b, ws_a)
        return smaller.issubset(larger) and (len(smaller) / len(larger)) >= min_ratio

    # ------------------------------------------------------------------
    # Agent Repository Protocol methods
    # ------------------------------------------------------------------

    async def find_duplicates(
        self,
        household_id: str,
        counterparty_norm: str | None,
        date_str: str = "",
        amount_vnd: int = 0,
        sha256: str | None = None,
        doc_kind: str | None = None,
        tx_type: str | None = None,
        **kwargs,
    ) -> list[Transaction]:
        if self._entity_firestore and household_id:
            self._sync_household_transactions_from_firestore(household_id)
            if sha256:
                self._sync_household_documents_from_firestore(household_id)

        target_date_str = date_str or kwargs.get("date", "")
        target_type = tx_type or kwargs.get("type")
        matches: list[Transaction] = []

        with self._lock:
            doc_snapshot = list(self.documents.values())
            tx_snapshot = list(self.transactions.values())

        if sha256:
            matching_doc_ids = {
                d.id
                for d in doc_snapshot
                if d.household_id == household_id and d.sha256 == sha256
            }
            for tx in tx_snapshot:
                if tx.household_id == household_id and tx.status != "rejected":
                    if tx.document_id in matching_doc_ids or any(
                        lid in matching_doc_ids for lid in tx.linked_document_ids
                    ):
                        matches.append(tx)

        try:
            target_d = date.fromisoformat(target_date_str)
        except ValueError:
            target_d = None

        for tx in tx_snapshot:
            if tx.household_id != household_id or tx.status == "rejected":
                continue
            if target_type and tx.type != target_type:
                continue
            if tx.amount_vnd != amount_vnd:
                continue

            date_ok = tx.date == target_date_str
            if not date_ok and target_d is not None:
                try:
                    tx_d = date.fromisoformat(tx.date)
                    if abs((target_d - tx_d).days) <= 1:
                        date_ok = True
                except ValueError:
                    pass

            if not date_ok:
                continue

            if doc_kind == "transfer" or tx.payment_method == "transfer":
                if tx not in matches:
                    matches.append(tx)
                continue

            tx_cp = normalize_text(tx.counterparty)
            if not counterparty_norm or not tx_cp or (counterparty_norm in tx_cp or tx_cp in counterparty_norm):
                if tx not in matches:
                    matches.append(tx)

        return matches

    async def price_history(
        self,
        household_id: str,
        item_norm: str,
        counterparty_norm: str | None = None,
        limit: int = 10,
    ) -> list[PricePoint]:
        clean_item = (item_norm or "").strip()
        if len(clean_item) < 2:
            return []
        if self._entity_firestore and household_id:
            self._sync_household_transactions_from_firestore(household_id)

        # Only include reference seed price catalog in ephemeral (non-persistent) test mode;
        # real persisted households only compare against their own historical purchases.
        pts: list[PricePoint] = (
            [
                p
                for p in self.price_points
                if len(p.item_norm) >= 2 and self._tokens_match(clean_item, p.item_norm)
            ]
            if not self._persistence_enabled
            else []
        )
        if household_id:
            tx_source = (
                self.list_transactions(household_id=household_id, status="recorded", tx_type="expense")
                if self._tx_cache_evicted
                else [
                    tx
                    for tx in list(self.transactions.values())
                    if tx.household_id == household_id and tx.status == "recorded" and tx.type == "expense"
                ]
            )
            for tx in tx_source:
                tx_cp_norm = normalize_text(tx.counterparty) or None
                for it in tx.items:
                    it_norm = normalize_text(it.name)
                    if (
                        len(it_norm) >= 2
                        and it.unit_price_vnd > 0
                        and self._tokens_match(clean_item, it_norm)
                    ):
                        pts.append(
                            PricePoint(
                                item_norm=it_norm,
                                counterparty_norm=tx_cp_norm,
                                unit_price_vnd=it.unit_price_vnd,
                                date=tx.date,
                                unit=getattr(it, "unit", None) or "Đơn vị",
                            )
                        )
        if counterparty_norm:
            cp_pts = [
                p
                for p in pts
                if p.counterparty_norm
                and self._tokens_match(counterparty_norm, p.counterparty_norm, min_ratio=0.5)
            ]
            if len(cp_pts) >= 3:
                return cp_pts[-limit:]
        return pts[-limit:]

    async def lookup_tax_code(self, tax_code: str) -> TaxCodeInfo | None:
        return self.tax_codes.get(tax_code.strip())

    # ------------------------------------------------------------------
    # Documents, Jobs & Transactions CRUD
    # ------------------------------------------------------------------

    def save_document(self, doc: DocumentRecord) -> DocumentRecord:
        with self._lock:
            if doc.id not in self.documents:
                evicted_docs: list[DocumentRecord] = []
                if doc.household_id:
                    hh_docs = [k for k, d in self.documents.items() if d.household_id == doc.household_id]
                    while len(hh_docs) >= self.MAX_DOCUMENTS_PER_HOUSEHOLD:
                        oldest_hh_doc = hh_docs.pop(0)
                        ev = self.documents.pop(oldest_hh_doc, None)
                        if ev is not None:
                            evicted_docs.append(ev)
                other_tenant_docs = {
                    k for k, d in self.documents.items() if d.household_id and d.household_id != doc.household_id
                }
                for _, ev in self._evict_oldest_if_full(
                    self.documents, self.MAX_DOCUMENTS, protected_keys=other_tenant_docs
                ):
                    if isinstance(ev, DocumentRecord):
                        evicted_docs.append(ev)
                if len(self.documents) >= self.MAX_DOCUMENTS * 2:
                    for _, ev in self._evict_oldest_if_full(self.documents, self.MAX_DOCUMENTS * 2):
                        if isinstance(ev, DocumentRecord):
                            evicted_docs.append(ev)
                # Only delete orphaned local files in ephemeral (non-persistent) mode.
                # In durable mode (Firestore / SQLite), eviction only bounds RAM cache
                # and MUST NEVER delete persisted accounting vouchers or GCS files.
                if not self._persistence_enabled:
                    for ev in evicted_docs:
                        if ev.storage_path and not any(
                            d.storage_path == ev.storage_path for d in self.documents.values()
                        ):
                            storage_service.delete_bytes(ev.storage_path)

            self.documents[doc.id] = doc
            dumped = doc.model_dump()
            if self._entity_firestore:
                self._fs_set(self.COL_DOCUMENTS, doc.id, dumped)
            elif self._firestore_db is not None:
                self._save_snapshot()
            elif self._persistence_enabled:
                self._sqlite_execute(
                    "INSERT OR REPLACE INTO documents (id, household_id, data) VALUES (?, ?, ?)",
                    (doc.id, doc.household_id, json.dumps(dumped, ensure_ascii=False)),
                )
            return doc

    def get_document(self, doc_id: str) -> DocumentRecord | None:
        if self._entity_firestore and doc_id:
            remote = self._fs_get(self.COL_DOCUMENTS, doc_id)
            if remote is not None:
                doc = DocumentRecord.model_validate(remote)
                self.documents[doc.id] = doc
                return doc
        cached = self.documents.get(doc_id)
        if cached is not None:
            return cached
        if self._persistence_enabled and self._firestore_db is None and doc_id and self._db_file.exists():
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute("SELECT data FROM documents WHERE id = ?", (doc_id,)).fetchone()
                if row:
                    doc = DocumentRecord.model_validate(json.loads(row[0]))
                    self.documents[doc.id] = doc
                    return doc
            except Exception as exc:
                logger.warning("SQLite get_document warning: %s", exc)
            finally:
                if conn is not None:
                    conn.close()
        return None

    def save_job(self, job: JobRecord) -> JobRecord:
        with self._lock:
            evicted: list[tuple[str, Any]] = []
            if job.id not in self.jobs:
                evicted = self._evict_oldest_if_full(self.jobs, self.MAX_JOBS)
            self.jobs[job.id] = job
            dumped = job.model_dump()
            if self._entity_firestore:
                self._fs_set(self.COL_JOBS, job.id, dumped)
                for ev_k, _ in evicted:
                    self._fs_delete(self.COL_JOBS, ev_k)
            elif self._firestore_db is None and self._persistence_enabled:
                self._sqlite_execute(
                    "INSERT OR REPLACE INTO jobs (id, household_id, data) VALUES (?, ?, ?)",
                    (job.id, job.household_id, json.dumps(dumped, ensure_ascii=False)),
                )
                for ev_k, _ in evicted:
                    self._sqlite_execute("DELETE FROM jobs WHERE id = ?", (ev_k,))
            return job

    def get_job(self, job_id: str) -> JobRecord | None:
        if self._entity_firestore and job_id:
            remote = self._fs_get(self.COL_JOBS, job_id)
            if remote is not None:
                job = JobRecord.model_validate(remote)
                self.jobs[job.id] = job
                return job
        return self.jobs.get(job_id)

    def list_transactions(
        self,
        household_id: str = "",
        status: str | None = None,
        tx_type: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> list[Transaction]:
        if self._entity_firestore and household_id:
            self._sync_household_transactions_from_firestore(household_id)
        if (
            self._tx_cache_evicted
            and self._persistence_enabled
            and self._firestore_db is None
            and household_id
            and self._db_file.exists()
        ):
            items: list[Transaction] = []
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                for (raw,) in conn.execute(
                    "SELECT data FROM transactions WHERE household_id = ?",
                    (household_id,),
                ):
                    items.append(Transaction.model_validate(json.loads(raw)))
            except Exception as exc:
                logger.warning("SQLite list_transactions warning: %s", exc)
                items = [t for t in self.transactions.values() if t.household_id == household_id]
            finally:
                if conn is not None:
                    conn.close()
        else:
            with self._lock:
                items = [t for t in self.transactions.values() if t.household_id == household_id]
        if status:
            items = [t for t in items if t.status == status]
        else:
            items = [t for t in items if t.status != "rejected"]
        if tx_type:
            items = [t for t in items if t.type == tx_type]
        if date_from:
            items = [t for t in items if t.date >= date_from]
        if date_to:
            items = [t for t in items if t.date <= date_to]

        items.sort(key=lambda x: (x.date, x.created_at), reverse=True)
        return items

    def get_transaction(self, tx_id: str) -> Transaction | None:
        if self._entity_firestore and tx_id:
            remote = self._fs_get(self.COL_TRANSACTIONS, tx_id)
            if remote is not None:
                tx = Transaction.model_validate(remote)
                self.transactions[tx.id] = tx
                return tx
        cached = self.transactions.get(tx_id)
        if cached is not None:
            return cached
        if self._persistence_enabled and self._firestore_db is None and tx_id and self._db_file.exists():
            conn: sqlite3.Connection | None = None
            try:
                conn = self._open_sqlite(initialize=True)
                row = conn.execute("SELECT data FROM transactions WHERE id = ?", (tx_id,)).fetchone()
                if row:
                    tx = Transaction.model_validate(json.loads(row[0]))
                    self.transactions[tx.id] = tx
                    return tx
            except Exception as exc:
                logger.warning("SQLite get_transaction warning: %s", exc)
            finally:
                if conn is not None:
                    conn.close()
        return None

    def save_transaction(self, tx: Transaction) -> Transaction:
        with self._lock:
            existing = self.transactions.get(tx.id)
            if existing is not None and existing.household_id and tx.household_id and existing.household_id != tx.household_id:
                raise PermissionError(f"Cross-tenant overwrite blocked for transaction id={tx.id}")
            evicted_any = False
            if tx.id not in self.transactions:
                if tx.household_id:
                    hh_txs = [k for k, t in self.transactions.items() if t.household_id == tx.household_id]
                    while len(hh_txs) >= self.MAX_TRANSACTIONS_PER_HOUSEHOLD:
                        rejected_k = next(
                            (k for k in hh_txs if self.transactions[k].status == "rejected"),
                            hh_txs[0],
                        )
                        hh_txs.remove(rejected_k)
                        if self.transactions.pop(rejected_k, None) is not None:
                            evicted_any = True
                other_tenant_txs = {
                    k for k, t in self.transactions.items() if t.household_id and t.household_id != tx.household_id
                }
                if self._evict_oldest_if_full(
                    self.transactions, self.MAX_TRANSACTIONS, protected_keys=other_tenant_txs
                ):
                    evicted_any = True
                if len(self.transactions) >= self.MAX_TRANSACTIONS * 2:
                    if self._evict_oldest_if_full(self.transactions, self.MAX_TRANSACTIONS * 2):
                        evicted_any = True
            if evicted_any:
                self._tx_cache_evicted = True

            self.transactions[tx.id] = tx
            dumped = tx.model_dump()
            # RAM cache eviction MUST NEVER delete persisted accounting transactions from Firestore/SQLite.
            if self._entity_firestore:
                self._fs_set(self.COL_TRANSACTIONS, tx.id, dumped)
            elif self._firestore_db is not None:
                self._save_snapshot()
            elif self._persistence_enabled:
                self._sqlite_execute(
                    "INSERT OR REPLACE INTO transactions (id, household_id, date, status, data) VALUES (?, ?, ?, ?, ?)",
                    (tx.id, tx.household_id, tx.date, tx.status, json.dumps(dumped, ensure_ascii=False)),
                )
            return tx

    def delete_transaction(self, tx_id: str) -> bool:
        with self._lock:
            existed_in_ram = self.transactions.pop(tx_id, None) is not None
            existed_in_db = False
            if self._entity_firestore:
                self._fs_delete(self.COL_TRANSACTIONS, tx_id)
                existed_in_db = True
            elif self._firestore_db is not None:
                if existed_in_ram:
                    self._save_snapshot()
            elif self._persistence_enabled:
                if self._db_file.exists():
                    conn: sqlite3.Connection | None = None
                    try:
                        conn = self._open_sqlite(initialize=True)
                        cur = conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
                        conn.commit()
                        existed_in_db = cur.rowcount > 0
                        self._sqlite_synced_mtime = self._current_sqlite_mtime()
                    except Exception as exc:
                        logger.warning("SQLite delete_transaction warning: %s", exc)
                    finally:
                        if conn is not None:
                            conn.close()
            return existed_in_ram or existed_in_db


repo = MemoryRepo()
register_session_persistence_hooks(
    save_revoked_jti=repo.save_revoked_jti,
    is_revoked_jti=repo.is_jti_revoked,
    load_token_version=repo.get_household_persisted_token_version,
)
