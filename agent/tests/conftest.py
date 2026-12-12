from __future__ import annotations

import pytest

from agent.client import reset_gemini_key_pool


@pytest.fixture(autouse=True)
def _isolate_gemini_env(monkeypatch: pytest.MonkeyPatch):
    """Ensure local backend/.env Gemini keys never leak into unit tests."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    for idx in range(1, 11):
        monkeypatch.delenv(f"GEMINI_API_KEY_{idx}", raising=False)
    reset_gemini_key_pool()
    yield
    reset_gemini_key_pool()
