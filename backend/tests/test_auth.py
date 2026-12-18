"""Pilot auth: email one-time codes, invite-only signup, bearer sessions, FERNET_KEY at startup."""
from __future__ import annotations

import dataclasses
import importlib.util
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from cryptography.fernet import Fernet

from app.auth import AuthDeps, invite_hash, new_invite_code, startup_problems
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
                auth_pepper=PEPPER, fernet_key=FERNET, dev_auth=False, environment="production")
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
