"""Pilot auth: email one-time codes, invite-only signup, bearer sessions, FERNET_KEY at startup."""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import importlib.util
import ssl
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from app import auth as auth_mod
from app.auth import (AuthDeps, SmtpSender, invite_hash, new_invite_code, normalise_invite, startup_problems,
                      startup_warnings)
from app.config import Settings
from app.llm.dev_provider import dev_provider
from app.main import app
from app.pipeline.orchestrator import Deps
from app.status import StatusBus

from .conftest import needs_db

FERNET = Fernet.generate_key().decode()
PEPPER = "p" * 48


# ---------- startup refuses unsafe settings (no database) ----------

def _s(**kw) -> Settings:
    base = dict(database_url="", smtp_host="smtp.example.com", smtp_from="coach@example.com",
                auth_pepper=PEPPER, fernet_key=FERNET, dev_auth=False, environment="production", cors_origins=())
    return Settings(**{**base, **kw})


def test_a_complete_production_config_starts():
    assert startup_problems(_s(), "gemini") == []


@pytest.mark.parametrize("kw, provider, needle", [
    (dict(dev_auth=True), "gemini", "IRONPATH_DEV_AUTH=1 is not allowed"),
    (dict(fernet_key=""), "gemini", "FERNET_KEY is not set"),
    (dict(fernet_key=""), "dev", "FERNET_KEY is not set"),                 # production needs it whatever the model
    (dict(fernet_key="not-a-key"), "gemini", "FERNET_KEY is not a valid Fernet key"),
    (dict(smtp_host=""), "gemini", "SMTP_HOST is not set"),
    (dict(smtp_from=""), "gemini", "SMTP_FROM is not set"),
    (dict(auth_pepper=""), "gemini", "AUTH_PEPPER is not set"),
    (dict(auth_pepper="short"), "gemini", "AUTH_PEPPER is too short"),
    (dict(environment="development", fernet_key=""), "gemini", "FERNET_KEY is not set"),   # any real model
    *[(dict(environment=e, dev_auth=True), "gemini", "IRONPATH_DEV_AUTH=1 is not allowed") for e in ("Production", " PRODUCTION ", "production\t")],
    (dict(environment="Production", fernet_key=""), "dev", "FERNET_KEY is not set"),
])
def test_startup_refuses_unsafe_settings(kw, provider, needle):
    problems = startup_problems(_s(**kw), provider)
    assert any(needle in p for p in problems)
    assert not any(v and v in " ".join(problems) for v in (FERNET, PEPPER))      # names only, never values


def test_local_dev_may_run_without_smtp_pepper_or_key():
    s = _s(environment="development", dev_auth=True, smtp_host="", smtp_from="", auth_pepper="", fernet_key="")
    assert startup_problems(s, "dev") == []


def test_gen_secrets_adds_only_what_is_missing(tmp_path):
    spec = importlib.util.spec_from_file_location("gen_secrets", Path(__file__).parents[1] / "scripts/gen_secrets.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    env = tmp_path / ".env"
    env.write_text("IRONPATH_LLM=gemini\nFERNET_KEY=keep-me")             # no trailing newline
    assert gen.add_missing(env) == ["AUTH_PEPPER"]
    text = env.read_text()
    assert "FERNET_KEY=keep-me\n" in text and text.count("FERNET_KEY") == 1    # an existing key is never replaced
    assert gen.add_missing(env) == [] and oct(env.stat().st_mode)[-3:] == "600"
    blank = tmp_path / "blank.env"                                            # as copied from .env.example
    blank.write_text("FERNET_KEY=\nIRONPATH_LLM=gemini\nexport AUTH_PEPPER=  \n")
    assert gen.add_missing(blank) == ["FERNET_KEY", "AUTH_PEPPER"]
    lines = blank.read_text().splitlines()
    assert [ln.split("=")[0] for ln in lines] == ["FERNET_KEY", "IRONPATH_LLM", "AUTH_PEPPER"]   # filled in place
    assert all(ln.split("=", 1)[1] for ln in lines)
    fresh = tmp_path / "new.env"
    assert gen.add_missing(fresh) == ["FERNET_KEY", "AUTH_PEPPER"]
    Fernet(fresh.read_text().split("FERNET_KEY=")[1].split("\n")[0].encode())      # a valid key


def test_invite_codes_are_readable_and_normalised():
    code = new_invite_code()
    assert len(code) == 14 and code.count("-") == 2 and not set(code) & set("01OIL")
    assert invite_hash(code.lower().replace("-", " -")) == invite_hash(code)
    raw = code.replace("-", "")
    for typed in (raw, raw.lower(), " ".join(raw[i:i + 4] for i in (0, 4, 8)), f" {raw[:6]}-{raw[6:]} ",
                  "-".join(raw)):
        assert normalise_invite(typed) == code and invite_hash(typed) == invite_hash(code)
    # stored hashes were made from the canonical form, so that form must hash exactly as before
    assert invite_hash(code) == hashlib.sha256(code.encode()).digest()
    assert normalise_invite(raw[:11]) == raw[:11]                          # too short: matches no invite


def test_smtp_starttls_verifies_the_certificate(monkeypatch):
    seen = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            seen["host"] = host

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, context=None):
            seen["context"] = context

        def login(self, user, password):
            seen["login"] = user

        def send_message(self, msg):
            seen["to"] = msg["To"]

    monkeypatch.setattr(auth_mod.smtplib, "SMTP", FakeSMTP)
    asyncio.run(SmtpSender("smtp.example.com", 587, "u", "pw", "coach@example.com")
                .send_login_code("a@example.com", "123456", 10))
    ctx = seen["context"]
    assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert seen["to"] == "a@example.com" and seen["login"] == "u"


def test_dev_auth_is_announced_loudly():
    assert startup_warnings(_s()) == []
    for kw in (dict(environment="development"), dict(environment="staging", smtp_host="")):
        warnings = startup_warnings(_s(dev_auth=True, **kw))
        assert len(warnings) == 1 and "X-User-Id" in warnings[0] and "ANY user" in warnings[0]
    assert "server log" in startup_warnings(_s(dev_auth=True, smtp_host=""))[0]
    assert "server log" not in startup_warnings(_s(dev_auth=True))[0]


# ---------- the API (database) ----------

class Outbox:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    async def send_login_code(self, to, code, minutes):
        self.sent.append((to, code))

    def last(self, to):
        return next(c for t, c in reversed(self.sent) if t == to)


@pytest.fixture
async def client(db, redis, settings, owner):
    s = dataclasses.replace(settings, dev_auth=False, auth_pepper=PEPPER)
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis), settings=s)
    outbox = Outbox()
    app.state.auth = AuthDeps(settings=s, pepper=PEPPER.encode(), mailer=outbox)
    await owner.execute("DELETE FROM login_codes")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        c.outbox, c.email = outbox, f"t-{__import__('uuid').uuid4().hex[:10]}@example.com"
        yield c


async def invite(owner, days=14) -> str:
    code = new_invite_code()
    await owner.fetchval("SELECT auth_create_invite($1, make_interval(days => $2), 'test')", invite_hash(code), days)
    return code


def signup_body(code, inv, email, **kw):
    return {"email": email, "code": code, "invite_code": inv, "birth_date": "1995-05-01",
            "timezone": "Asia/Kolkata", "health_data_consent": True, **kw}


async def code_for(client, email=None) -> str:
    email = email or client.email
    assert (await client.post("/api/v1/auth/code", json={"email": email})).status_code == 202
    return client.outbox.last(email.strip().lower())       # sent to the normalised address


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@needs_db
async def test_invite_signup_login_and_logout(client, owner):
    inv = await invite(owner)
    code = await code_for(client, " " + client.email.upper() + " ")                       # normalised
    r = await client.post("/api/v1/auth/login", json={"email": client.email, "code": code})
    assert r.status_code == 404 and r.json()["detail"] == "no_account"        # the code is not spent
    r = await client.post("/api/v1/auth/signup", json=signup_body(code, inv, email=client.email))
    assert r.status_code == 201
    token, uid = r.json()["token"], r.json()["user_id"]
    me = await client.get("/api/v1/me", headers=bearer(token))
    assert me.status_code == 200 and me.json()["email"] == client.email and me.json()["user_id"] == uid
    consent = await owner.fetchrow("SELECT consent, granted, policy_version FROM user_consents WHERE user_id = $1",
                                   UUID(uid))
    assert tuple(consent) == ("health_data", True, "v1")
    assert await owner.fetchval("SELECT used_by FROM pilot_invites WHERE code_hash = $1", invite_hash(inv)) == UUID(uid)
    assert await owner.fetchval("SELECT count(*) FROM auth_sessions WHERE token_hash = $1",
                                __import__("hashlib").sha256(token.encode()).digest()) == 1     # hash only

    second = await client.post("/api/v1/auth/login", json={"email": client.email, "code": await code_for(client)})
    assert second.status_code == 200 and second.json()["user_id"] == uid
    assert (await client.post("/api/v1/auth/logout", headers=bearer(token))).status_code == 204
    assert (await client.get("/api/v1/me", headers=bearer(token))).status_code == 401
    assert (await client.get("/api/v1/me", headers=bearer(second.json()["token"]))).status_code == 200


@needs_db
async def test_codes_are_single_use_short_lived_and_limited(client, owner):
    inv = await invite(owner)
    code = await code_for(client)
    assert (await client.post("/api/v1/auth/signup", json=signup_body(code, inv, email=client.email))).status_code == 201
    login = {"email": client.email, "code": code}
    assert (await client.post("/api/v1/auth/login", json=login)).status_code == 401         # spent

    old = await code_for(client)
    new = await code_for(client)
    if old != new:
        assert (await client.post("/api/v1/auth/login", json={"email": client.email, "code": old})).status_code == 401

    fresh = await code_for(client)
    wrong = "000000" if fresh != "000000" else "111111"
    for _ in range(5):
        assert (await client.post("/api/v1/auth/login", json={"email": client.email, "code": wrong})).status_code == 401
    assert (await client.post("/api/v1/auth/login", json={"email": client.email, "code": fresh})).status_code == 401  # burnt

    expiring = await code_for(client)
    await owner.execute("UPDATE login_codes SET expires_at = now() - interval '1 second' WHERE used_at IS NULL")
    assert (await client.post("/api/v1/auth/login", json={"email": client.email, "code": expiring})).status_code == 401
    r = await client.post("/api/v1/auth/code", json={"email": client.email})
    assert r.status_code == 429                                               # 6th code this hour


@needs_db
async def test_signup_needs_a_valid_invite_and_an_adult(client, owner):
    code = await code_for(client)
    bad = await client.post("/api/v1/auth/signup", json=signup_body(code, "ABCD-EFGH-JKMN", email=client.email))
    assert bad.status_code == 403 and "invite" in bad.json()["detail"]
    young = (date.today() - timedelta(days=17 * 365)).isoformat()
    inv = await invite(owner)
    minor = await client.post("/api/v1/auth/signup", json=signup_body(code, inv, birth_date=young, email=client.email))
    assert minor.status_code == 403 and "18+" in minor.json()["detail"]
    assert (await client.post("/api/v1/auth/signup",                          # neither spent the code or invite
                              json=signup_body(code, inv, email=client.email))).status_code == 201

    other = "second-" + client.email
    reuse = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client, other), inv, email=other))
    assert reuse.status_code == 403                                           # single use
    expired = await invite(owner, days=0)
    late = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client, other), expired, email=other))
    assert late.status_code == 403
    again = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client), await invite(owner), email=client.email))
    assert again.status_code == 409                                           # one account per email
    for field, value in (("health_data_consent", False), ("timezone", "Mars/Olympus"), ("code", "12ab56")):
        r = await client.post("/api/v1/auth/signup",
                              json={**signup_body("123456", inv, email=client.email), field: value})
        assert r.status_code == 422


@needs_db
async def test_sessions_are_per_user_and_expire(client, owner):
    tokens = {}
    for email in ("a-" + client.email, "b-" + client.email):
        r = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client, email),
                                                                      await invite(owner), email=email))
        tokens[email] = r.json()
    a, b = tokens["a-" + client.email], tokens["b-" + client.email]
    assert (await client.get("/api/v1/me", headers=bearer(a["token"]))).json()["user_id"] == a["user_id"]

    # b's confirmation card is invisible to a (row-level security), so a cannot spend it
    ev = await owner.fetchval(
        "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
        "context_hash, prompt_version, engine_version, rules_version) "
        "VALUES ($1,'chat','none','none','[]','x','t','t','t') RETURNING id", UUID(b["user_id"]))
    card = await owner.fetchval("INSERT INTO pending_confirmations (user_id, event_id, kind, payload) "
                                "VALUES ($1, $2, 'change_goal', '{\"goal_type\": \"fat_loss\"}') RETURNING id",
                                UUID(b["user_id"]), ev)
    assert (await client.post(f"/api/v1/confirmations/{card}", headers=bearer(a["token"]))).status_code == 410
    assert await owner.fetchval("SELECT used_at FROM pending_confirmations WHERE id = $1", card) is None

    await owner.execute("UPDATE auth_sessions SET expires_at = now() - interval '1 second' WHERE user_id = $1",
                        UUID(a["user_id"]))
    assert (await client.get("/api/v1/me", headers=bearer(a["token"]))).status_code == 401
    for h in ({}, bearer("made-up-token"), {"Authorization": "Basic eDp5"}):
        assert (await client.get("/api/v1/me", headers=h)).status_code == 401


@needs_db
async def test_x_user_id_works_only_in_dev_mode(client, owner):
    r = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client), await invite(owner), email=client.email))
    uid = r.json()["user_id"]
    assert (await client.get("/api/v1/me", headers={"X-User-Id": uid})).status_code == 401
    app.state.deps.settings = dataclasses.replace(app.state.deps.settings, dev_auth=True)
    assert (await client.get("/api/v1/me", headers={"X-User-Id": uid})).json()["user_id"] == uid


@needs_db
async def test_auth_tables_are_closed_to_the_app_roles(db):
    from app.db import user_tx
    for pool in (db.api, db.engine):
        async with user_tx(pool, "00000000-0000-0000-0000-000000000000") as c:
            for table in ("pilot_invites", "login_codes", "auth_sessions"):
                with pytest.raises(Exception, match="permission denied"):
                    async with c.transaction():
                        await c.fetch(f"SELECT * FROM {table}")
    async with user_tx(db.api, "00000000-0000-0000-0000-000000000000") as c:
        with pytest.raises(Exception, match="permission denied"):
            await c.fetchval("SELECT auth_create_invite('\\x00'::bytea, interval '1 day', 'x')")


# ---------- hardening (0012_auth_hardening.sql) ----------

async def _as_role(dsn, role, user_id="00000000-0000-0000-0000-000000000000"):
    c = await asyncpg.connect(dsn)
    await c.execute(f"SET ROLE {role}")
    await c.execute("SELECT set_config('app.user_id', $1, false)", str(user_id))
    return c


@needs_db
async def test_concurrent_code_requests_respect_the_hourly_limit(migrated_dsn, owner):
    email = f"race-{__import__('uuid').uuid4().hex[:8]}@example.com"
    conns = [await _as_role(migrated_dsn, "app_api") for _ in range(8)]

    async def ask(c, i):
        try:
            async with c.transaction():      # held open a moment, as a slow request would
                await c.execute("SELECT auth_store_code($1, $2, interval '10 minutes', 5, 10)",
                                email, bytes([i]) * 32)
                await asyncio.sleep(0.2)
            return "stored"
        except asyncpg.PostgresError as e:
            return e.sqlstate

    try:
        results = await asyncio.gather(*(ask(c, i) for i, c in enumerate(conns)))
    finally:
        for c in conns:
            await c.close()
    assert sorted(results) == ["IP429"] * 3 + ["stored"] * 5
    assert await owner.fetchval("SELECT count(*) FROM login_codes WHERE email = $1", email) == 5
    assert await owner.fetchval("SELECT count(*) FROM login_codes WHERE email = $1 AND used_at IS NULL", email) == 1


@needs_db
async def test_wrong_guesses_are_capped_per_email_across_codes(client, owner):
    assert app.state.auth.settings.login_max_failed_per_day == 10
    await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client), await invite(owner),
                                                               email=client.email))
    login = lambda code: client.post("/api/v1/auth/login", json={"email": client.email, "code": code})  # noqa: E731
    first = await code_for(client)
    for _ in range(5):                                           # burns the first code
        assert (await login("000000" if first != "000000" else "111111")).status_code == 401
    good = await code_for(client)
    wrong = "000000" if good != "000000" else "111111"
    for _ in range(4):
        assert (await login(wrong)).status_code == 401           # 9 wrong guesses in 24 h
    r = await login(wrong)                                       # the 10th locks the email
    assert r.status_code == 429 and "wrong codes" in r.json()["detail"]
    assert await owner.fetchval("SELECT count(*) FROM login_codes WHERE email = $1 AND used_at IS NULL",
                                client.email) == 0               # open codes are burnt
    assert (await login(good)).status_code == 429                # even the right code no longer works
    r = await client.post("/api/v1/auth/code", json={"email": client.email})
    assert r.status_code == 429 and "wrong codes" in r.json()["detail"]
    # a day later the window has moved on
    await owner.execute("UPDATE login_codes SET created_at = created_at - interval '25 hours' WHERE email = $1",
                        client.email)
    again = await code_for(client)
    assert (await login(again)).status_code == 200


@needs_db
async def test_a_locked_email_burns_codes_it_already_had(migrated_dsn, owner):
    email = f"lock-{__import__('uuid').uuid4().hex[:8]}@example.com"
    await owner.execute("INSERT INTO login_codes (email, code_hash, expires_at, attempts, used_at, created_at) "
                        "VALUES ($1, '\\x01', now(), 10, now(), now() - interval '2 hours')", email)
    await owner.execute("INSERT INTO login_codes (email, code_hash, expires_at) VALUES ($1, '\\x02', now() + "
                        "interval '10 minutes')", email)               # issued before the cap was reached
    c = await _as_role(migrated_dsn, "app_api")
    try:
        assert await c.fetchval("SELECT auth_check_code($1, '\\x02', 5, 10)", email) == "locked"
    finally:
        await c.close()
    assert await owner.fetchval("SELECT count(*) FROM login_codes WHERE email = $1 AND used_at IS NULL", email) == 0


@needs_db
async def test_account_deletion_removes_every_auth_trace(client, owner, migrated_dsn):
    inv = await invite(owner)
    await owner.execute("UPDATE pilot_invites SET note = 'tester: Jane Doe' WHERE code_hash = $1", invite_hash(inv))
    r = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client), inv, email=client.email))
    uid = UUID(r.json()["user_id"])
    await client.post("/api/v1/auth/login", json={"email": client.email, "code": await code_for(client)})
    await code_for(client)                                       # an open code too
    assert await owner.fetchval("SELECT count(*) FROM auth_sessions WHERE user_id = $1", uid) == 2

    c = await _as_role(migrated_dsn, "account_deletion", uid)    # how the deletion job runs (spec §2)
    try:
        async with c.transaction():
            assert await c.fetchval("SELECT count(*) FROM auth_sessions") == 2     # its own rows, and only those
            await c.execute("DELETE FROM user_consents WHERE user_id = $1", uid)
            assert await c.execute("DELETE FROM users WHERE id = $1", uid) == "DELETE 1"
    finally:
        await c.close()
    assert await owner.fetchval("SELECT count(*) FROM users WHERE id = $1 OR email = $2", uid, client.email) == 0
    assert await owner.fetchval("SELECT count(*) FROM auth_sessions WHERE user_id = $1", uid) == 0
    assert await owner.fetchval("SELECT count(*) FROM login_codes WHERE email = $1", client.email) == 0
    inv_row = await owner.fetchrow("SELECT used_by, used_at, note FROM pilot_invites WHERE code_hash = $1",
                                   invite_hash(inv))
    assert inv_row["used_by"] is None and inv_row["note"] is None and inv_row["used_at"] is not None  # still spent


@needs_db
async def test_account_deletion_waits_for_a_code_request_in_flight(migrated_dsn, owner):
    email = f"gone-{__import__('uuid').uuid4().hex[:8]}@example.com"
    uid = await owner.fetchval("INSERT INTO users (email, birth_date, timezone) VALUES ($1, '1990-01-01', 'UTC') "
                               "RETURNING id", email)
    api = await _as_role(migrated_dsn, "app_api")
    dele = await _as_role(migrated_dsn, "account_deletion", uid)
    try:
        tx = api.transaction()
        await tx.start()                                         # POST /auth/code, not yet committed
        await api.execute("SELECT auth_store_code($1, '\\x01', interval '10 minutes', 5, 10)", email)

        async def delete_user():
            async with dele.transaction():
                await dele.execute("DELETE FROM users WHERE id = $1", uid)

        job = asyncio.create_task(delete_user())
        await asyncio.sleep(0.3)
        assert not job.done()                                    # the trigger waits for the email lock
        await tx.commit()
        await asyncio.wait_for(job, 5)
    finally:
        await api.close()
        await dele.close()
    assert await owner.fetchval("SELECT count(*) FROM login_codes WHERE email = $1", email) == 0


@needs_db
async def test_login_codes_are_kept_24_hours_at_most(migrated_dsn, owner):
    tag = __import__('uuid').uuid4().hex[:8]
    old, recent, asker = (f"{k}-{tag}@example.com" for k in ("old", "recent", "asker"))
    await owner.execute("INSERT INTO login_codes (email, code_hash, expires_at, created_at, attempts) VALUES "
                        "($1, '\\x01', now() - interval '25 hours', now() - interval '25 hours', 0), "
                        "($2, '\\x02', now() - interval '23 hours', now() - interval '23 hours', 4)", old, recent)
    api = await _as_role(migrated_dsn, "app_api")
    try:                                                         # any code request purges, whatever the email
        await api.execute("SELECT auth_store_code($1, '\\x03', interval '10 minutes', 5, 10)", asker)
    finally:
        await api.close()
    counts = {e: await owner.fetchval("SELECT count(*) FROM login_codes WHERE email = $1", e)
              for e in (old, recent, asker)}
    assert counts == {old: 0, recent: 1, asker: 1}               # recent guesses still count toward the cap
    assert await owner.fetchval("SELECT auth_failed_guesses($1)", recent) == 4


@needs_db
async def test_signup_for_a_soft_deleted_email_keeps_the_code(client, owner):
    r = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client), await invite(owner),
                                                               email=client.email))
    assert r.status_code == 201
    await owner.execute("UPDATE users SET deleted_at = now() WHERE email = $1", client.email)
    code = await code_for(client)
    assert (await client.post("/api/v1/auth/login", json={"email": client.email, "code": code})).status_code == 404
    r = await client.post("/api/v1/auth/signup", json=signup_body(code, await invite(owner), email=client.email))
    assert r.status_code == 409 and "being deleted" in r.json()["detail"]
    assert await owner.fetchval("SELECT count(*) FROM login_codes WHERE email = $1 AND used_at IS NULL "
                                "AND attempts = 0", client.email) == 1     # the code was neither spent nor tried
    with pytest.raises(asyncpg.PostgresError, match="being deleted"):      # the SQL function agrees
        await owner.fetchval("SELECT auth_signup($1, '\\x00', '1990-01-01', 'UTC', 'v1')", client.email)


@needs_db
async def test_every_security_definer_function_searches_pg_temp_last(owner):
    rows = await owner.fetch("SELECT p.oid::regprocedure::text AS f, p.proconfig FROM pg_proc p "
                             "WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef")
    assert len(rows) >= 10                                      # record_extracted_fact, the auth_* functions...
    bad = [r["f"] for r in rows
           if not any(c.startswith("search_path=") and c.replace(" ", "").endswith(",pg_temp")
                      for c in (r["proconfig"] or []))]
    assert bad == []


@needs_db
async def test_last_active_at_follows_use_at_most_daily(client, owner):
    r = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client), await invite(owner),
                                                               email=client.email))
    uid, token = UUID(r.json()["user_id"]), r.json()["token"]
    await owner.execute("UPDATE users SET last_active_at = now() - interval '3 days' WHERE id = $1", uid)
    assert (await client.get("/api/v1/me", headers=bearer(token))).status_code == 200
    first = await owner.fetchval("SELECT last_active_at FROM users WHERE id = $1", uid)
    assert await owner.fetchval("SELECT now() - $1::timestamptz < interval '1 minute'", first)
    assert (await client.get("/api/v1/me", headers=bearer(token))).status_code == 200
    assert await owner.fetchval("SELECT last_active_at FROM users WHERE id = $1", uid) == first   # not every request


@needs_db
async def test_birth_date_must_be_plausible(client, owner):
    inv, code = await invite(owner), await code_for(client)
    today = date.today()
    for birth in (today + timedelta(days=400), date(today.year - 102, 1, 1), date(1890, 6, 1)):
        r = await client.post("/api/v1/auth/signup",
                              json=signup_body(code, inv, birth_date=birth.isoformat(), email=client.email))
        assert r.status_code == 422 and "birth date" in r.json()["detail"]
    for birth in (date(2100, 1, 1), date(1890, 6, 1)):          # the SQL function refuses them too
        with pytest.raises(asyncpg.PostgresError, match="birth date out of range"):
            await owner.fetchval("SELECT auth_signup($1, $2, $3, 'UTC', 'v1')", client.email,
                                 invite_hash(inv), birth)
    old = date(today.year - 99, 1, 1).isoformat()               # 98 or 99: allowed, and nothing was spent above
    assert (await client.post("/api/v1/auth/signup",
                              json=signup_body(code, inv, birth_date=old, email=client.email))).status_code == 201


# ---------- the reply stream and the dev chat page (21 Dec: clients read the stream with fetch + bearer) ----------

@needs_db
async def test_the_reply_stream_opens_only_with_its_owners_token(client, owner):
    async def new_user(email):
        r = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client, email), await invite(owner), email))
        return r.json()["token"]
    mine, theirs = await new_user(client.email), await new_user("other-" + client.email)
    r = await client.post("/api/v1/coach/chat", json={"message": "hi coach", "idempotency_key": "stream-key-1"},
                          headers=bearer(mine))
    assert r.status_code == 202
    url = f"/api/v1/coach/stream/{r.json()['event_id']}"
    done = await client.get(url, headers=bearer(mine))
    assert done.status_code == 200 and done.headers["content-type"].startswith("text/event-stream")
    assert "event: received\n" in done.text and "event: done\n" in done.text
    again = await client.get(url, headers=bearer(mine))         # a reconnect replays every step from the start
    assert again.text.replace(": keepalive\n\n", "") == done.text.replace(": keepalive\n\n", "")
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, params={"token": mine})).status_code == 401              # never from the URL
    assert (await client.get(url, headers=bearer(theirs))).status_code == 404


@needs_db
async def test_a_confirm_card_works_once_and_only_for_its_owner(client, owner):
    """What the dev chat page's Confirm button does, with real sign-in tokens."""
    async def new_user(email):
        r = await client.post("/api/v1/auth/signup", json=signup_body(await code_for(client, email), await invite(owner), email))
        return r.json()["token"], UUID(r.json()["user_id"])
    (mine, uid), (theirs, _) = await new_user(client.email), await new_user("other-" + client.email)
    lineage = await owner.fetchval(
        "INSERT INTO health_constraints (user_id, constraint_type, body_region, status, capture_method, description_enc) "
        "VALUES ($1, 'pain', 'knee', 'active', 'form', 'x') RETURNING lineage_id", uid)
    event = await owner.fetchval(
        "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
        "context_hash, prompt_version, engine_version, rules_version) "
        "VALUES ($1,'chat','none','modify','[]','x','t','t','t') RETURNING id", uid)
    card = await owner.fetchval(
        "INSERT INTO pending_confirmations (user_id, event_id, kind, payload) "
        "VALUES ($1, $2, 'resolve_constraint', jsonb_build_object('constraint_lineage_id', $3::text)) RETURNING id",
        uid, event, str(lineage))
    current = "SELECT status FROM health_constraints WHERE user_id = $1 AND voided_at IS NULL"
    url = f"/api/v1/confirmations/{card}"
    assert (await client.post(url)).status_code == 401
    assert (await client.post(url, headers=bearer(theirs))).status_code == 410       # as if it did not exist
    assert await owner.fetchval(current, uid) == "active"
    r = await client.post(url, headers=bearer(mine))
    assert r.status_code == 200 and r.json()["kind"] == "resolve_constraint"
    assert await owner.fetchval(current, uid) == "resolved"
    assert (await client.post(url, headers=bearer(mine))).status_code == 410         # a second click
