"""Phase 1 tests: Critical infrastructure, production DB enforcement, auth & job recovery."""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from intelligence.config import is_production, validate_production_database_url
from intelligence.database import (
    JobRunLog,
    check_database_health,
    get_session,
    init_db,
    recover_stale_jobs,
)


def test_production_rejects_missing_or_sqlite_database_url(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    assert is_production() is True

    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        validate_production_database_url("")

    with pytest.raises(RuntimeError, match="SQLite is not permitted"):
        validate_production_database_url("sqlite:///tmp/intelligence.db")

    # PostgreSQL URL is accepted
    validate_production_database_url("postgresql://user:pass@host:5432/dbname")


def test_dev_allows_sqlite(monkeypatch):
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("FLASK_ENV", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    assert is_production() is False
    validate_production_database_url("sqlite:///data/intelligence.db")


def test_database_health_and_stale_job_recovery(monkeypatch):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    url = f"sqlite:///{path}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("ENV", raising=False)
    try:
        init_db(url)
        health = check_database_health(url)
        assert health["ok"] is True
        assert health["dialect"] == "sqlite"
        assert health["persistent"] is False
        assert health["latency_ms"] >= 0

        s = get_session(url)
        try:
            old_job = JobRunLog(
                job_name="news_pipeline",
                started_at=datetime.now(timezone.utc) - timedelta(minutes=60),
                status="running",
            )
            fresh_job = JobRunLog(
                job_name="full_refresh",
                started_at=datetime.now(timezone.utc) - timedelta(minutes=2),
                status="running",
            )
            s.add_all([old_job, fresh_job])
            s.commit()

            recovered = recover_stale_jobs(s, max_age_minutes=30)
            assert recovered == 1

            s.refresh(old_job)
            s.refresh(fresh_job)
            assert old_job.status == "timed_out"
            assert old_job.finished_at is not None
            assert fresh_job.status == "running"
        finally:
            s.close()
    finally:
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


def test_refresh_endpoint_requires_mandatory_secret(monkeypatch):
    import app as flask_app

    client = flask_app.app.test_client()

    # 1. Unset secret -> 503 disabled
    monkeypatch.delenv("INTEL_CRON_SECRET", raising=False)
    res_unset = client.post("/api/intel/refresh", json={"mode": "report"})
    assert res_unset.status_code == 503

    # 2. Wrong secret -> 401
    monkeypatch.setenv("INTEL_CRON_SECRET", "super-secret-token")
    res_bad = client.post(
        "/api/intel/refresh",
        headers={"X-Cron-Secret": "wrong-token"},
        json={"mode": "report"},
    )
    assert res_bad.status_code == 401

    # 3. Missing header -> 401
    res_missing = client.post("/api/intel/refresh", json={"mode": "report"})
    assert res_missing.status_code == 401

    # 4. Valid Bearer token -> authorized (200)
    res_ok = client.post(
        "/api/intel/refresh",
        headers={"Authorization": "Bearer super-secret-token"},
        json={"mode": "unknown_mode"},
    )
    # Reaches handler past auth and returns 400 for invalid mode (not 401/503)
    assert res_ok.status_code == 400


def test_health_endpoint(monkeypatch):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    url = f"sqlite:///{path}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("ENV", raising=False)
    try:
        import app as flask_app

        client = flask_app.app.test_client()
        res = client.get("/api/intel/health")
        assert res.status_code == 200
        payload = res.get_json()
        assert payload["status"] == "ok"
        assert payload["database"]["ok"] is True
        assert "latency_ms" in payload["database"]
    finally:
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
