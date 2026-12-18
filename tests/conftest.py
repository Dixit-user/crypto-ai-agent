"""Test isolation: keep the suite on the in-memory fallbacks.

The CRUD layer mirrors writes into memory when PostgreSQL/Redis are unreachable,
which is exactly what unit tests should exercise. Pointing the URLs at a closed
port makes that deterministic even when a developer has a real database running
locally (otherwise pooled asyncpg connections leak across ``asyncio.run`` loops
and tests write rows into the live database).
"""
from __future__ import annotations

import os

import pytest

os.environ["DATABASE_URL"] = "postgresql+asyncpg://postgres:postgres@127.0.0.1:9/crypto_scalping_tests"
os.environ["REDIS_URL"] = "redis://127.0.0.1:9/0"
os.environ.setdefault("NEWS_CHECK_ENABLED", "false")
os.environ.setdefault("FX_LIVE_ENABLED", "false")


@pytest.fixture(autouse=True)
def isolate_scan_reports(tmp_path, monkeypatch):
    """Never let the suite overwrite the live agent's scanner/audit files."""
    from config.settings import settings
    from filters import scanner

    monkeypatch.setattr(scanner, "REPORT_PATH", tmp_path / "scan_report.json")
    monkeypatch.setattr(scanner, "AUDIT_PATH", tmp_path / "scan_audit_latest.json")
    monkeypatch.setattr(scanner, "_last_report", {})
    # The orchestrator tests run a real scan; keep the locked-idea board off the
    # live reports/ file so a synthetic ETH snapshot cannot leak into the UI.
    monkeypatch.setattr(settings, "OPPORTUNITY_STATE_PATH", str(tmp_path / "opportunities_lock.json"))
