from __future__ import annotations

import pytest
import backend.app.repositories.memory as memory_mod
from backend.app.repositories.memory import repo
from backend.app.services.storage import storage_service


@pytest.fixture(autouse=True, scope="session")
def isolate_runtime_data(tmp_path_factory: pytest.TempPathFactory):
    """Redirect MemoryRepo DB_FILE, STATE_FILE, and StorageService base_dir to a temp directory during pytest."""
    tmp_root = tmp_path_factory.mktemp("keiki_test_runtime")
    test_state_file = tmp_root / "keiki_runtime_state.json"
    test_db_file = tmp_root / "keiki_test.db"
    test_uploads_dir = tmp_root / "uploads"
    test_uploads_dir.mkdir(parents=True, exist_ok=True)

    orig_mod_state = memory_mod.STATE_FILE
    orig_repo_state = repo._state_file
    orig_mod_db = memory_mod.DB_FILE
    orig_repo_db = repo._db_file
    orig_storage_dir = storage_service.base_dir

    memory_mod.STATE_FILE = test_state_file
    repo._state_file = test_state_file
    memory_mod.DB_FILE = test_db_file
    repo._db_file = test_db_file
    repo._sqlite_initialized_path = None
    storage_service.base_dir = test_uploads_dir
    repo.reset_to_seed()
    try:
        yield
    finally:
        repo.reset_to_seed()
        memory_mod.STATE_FILE = orig_mod_state
        repo._state_file = orig_repo_state
        memory_mod.DB_FILE = orig_mod_db
        repo._db_file = orig_repo_db
        repo._sqlite_initialized_path = None
        storage_service.base_dir = orig_storage_dir
