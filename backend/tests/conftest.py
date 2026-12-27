"""Test fixtures. DB-backed tests need a Postgres 16 server and Redis:

  TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/ironpath_test   (superuser; the DB is recreated)
  TEST_REDIS_URL=redis://localhost:6379/15                                        (this DB is flushed)

They are skipped when TEST_DATABASE_URL is not set.
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
from redis.asyncio import Redis

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "db"))
sys.path.insert(0, str(ROOT / "backend"))

os.environ.setdefault("IRONPATH_SKIP_DOTENV", "1")   # tests never read backend/.env or its API key

from migrate import migrate  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import Database, user_tx  # noqa: E402

DSN = os.environ.get("TEST_DATABASE_URL")
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
needs_db = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")


@pytest.fixture(autouse=True)
def no_shell_model_config(monkeypatch):
    """Tests never take model names, budget shares, auth settings or keys from the shell: an exported
    GEMINI_*_FALLBACK_MODEL would give a provider built with no fallback one anyway."""
    for key in list(os.environ):
        if key.startswith(("GEMINI_", "SMTP_")) or key in (
                "GOOGLE_API_KEY", "IRONPATH_LLM", "IRONPATH_ENV", "IRONPATH_CORS_ORIGINS", "IRONPATH_DEV_AUTH", "AUTH_PEPPER", "FERNET_KEY",
                "SESSION_TTL_DAYS", "PRIVACY_POLICY_VERSION"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("IRONPATH_DOCTOR_STEP", "1")   # the rule itself; test_doctor_step.py also covers it switched off


def _admin_dsn(dsn: str) -> tuple[str, str]:
    base, name = dsn.rsplit("/", 1)
    return base + "/postgres", name


@pytest.fixture(scope="session")
def migrated_dsn() -> str:
    if not DSN:
        pytest.skip("TEST_DATABASE_URL not set")

    async def setup():
        admin, name = _admin_dsn(DSN)
        c = await asyncpg.connect(admin)
        await c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await c.execute(f'CREATE DATABASE "{name}"')
        await c.close()
        await migrate(DSN)

    asyncio.run(setup())
    return DSN


@pytest.fixture
async def db(migrated_dsn):
    d = Database(migrated_dsn)
    await d.connect(min_size=1, max_size=4)
    yield d
    await d.close()


@pytest.fixture
async def owner(migrated_dsn):
    """Superuser connection for test setup only (bypasses RLS)."""
    c = await asyncpg.connect(migrated_dsn)
    yield c
    await c.close()


@pytest.fixture
async def redis():
    r = Redis.from_url(REDIS_URL)
    await r.flushdb()
    yield r
    await r.aclose()


@pytest.fixture
def settings() -> Settings:
    return Settings(database_url=DSN or "", redis_url=REDIS_URL, s2_timeout_s=1.0, s7_timeout_s=2.0,
                    lock_wait_s=5.0)


async def make_user(db: Database, tz: str = "Asia/Kolkata", birth: date = date(1995, 5, 1)) -> UUID:
    uid = uuid4()
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO users (id, email, birth_date, timezone) VALUES ($1, $2, $3, $4)",
                        uid, f"{uid}@test.local", birth, tz)
        await c.execute("INSERT INTO user_consents (user_id, consent, granted, policy_version) "
                        "VALUES ($1, 'health_data', true, 'v1')", uid)
    return uid
