"""Auth routes (pilot): request a code, log in, sign up with an invite, log out.

Flow: POST /auth/code sends a 6-digit code to the email. POST /auth/login with that code returns a
bearer token, or 404 no_account (the code is not spent then, so the client can go straight on to
POST /auth/signup with the same code plus the invite, birth date, timezone and health-data consent).
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from ..auth import AuthDeps, code_hash, invite_hash, new_login_code, new_token, token_hash
from ..db import user_tx

log = logging.getLogger("ironpath")
router = APIRouter(prefix="/api/v1")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
NO_USER = "00000000-0000-0000-0000-000000000000"     # app.user_id for steps that precede a user


def auth_deps(request: Request) -> AuthDeps:
    return request.app.state.auth


class EmailIn(BaseModel):
    email: str = Field(max_length=254)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not EMAIL.match(v):
            raise ValueError("not an email address")
        return v


class LoginIn(EmailIn):
    code: str = Field(pattern=r"^\s*\d{6}\s*$")


class SignupIn(LoginIn):
    invite_code: str = Field(min_length=8, max_length=40)
    birth_date: date
    timezone: str = Field(max_length=64)
    health_data_consent: Literal[True]       # required to coach at all (spec §3 onboarding)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("unknown timezone")
        return v


class SessionOut(BaseModel):
    token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user_id: UUID


MAX_AGE = 100     # a sanity bound on typos, not a policy on who may join (also in auth_signup)


def _age(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


async def _session(conn: asyncpg.Connection, a: AuthDeps, user_id: UUID) -> SessionOut:
    token = new_token()
    expires = await conn.fetchval("SELECT auth_start_session($1, $2, make_interval(days => $3))",
                                  user_id, token_hash(token), a.settings.session_ttl_days)
    return SessionOut(token=token, expires_at=expires, user_id=user_id)


LOCKED = (429, "too many wrong codes for this email; try again tomorrow")


async def _spend_code(request: Request, a: AuthDeps, body: LoginIn) -> None:
    """Checks and spends the code in its own transaction, so a wrong guess is counted even though
    the request then fails (an exception inside one shared transaction would roll the count back)."""
    s = a.settings
    async with user_tx(request.app.state.deps.db.api, NO_USER) as conn:
        ok = await conn.fetchval("SELECT auth_check_code($1, $2, $3, $4)", body.email,
                                 code_hash(a.pepper, body.email, body.code), s.login_code_max_attempts,
                                 s.login_max_failed_per_day)
    if ok == "locked":
        raise HTTPException(*LOCKED)
    if ok != "ok":
        raise HTTPException(401, "the code is wrong or has expired")


@router.post("/auth/code", status_code=202)
async def request_code(body: EmailIn, request: Request, a: AuthDeps = Depends(auth_deps)) -> dict[str, bool]:
    """Always 202 for a well-formed email, whether or not it has an account."""
    s, code = a.settings, new_login_code()
    try:
        async with user_tx(request.app.state.deps.db.api, NO_USER) as conn:
            await conn.execute("SELECT auth_store_code($1, $2, make_interval(mins => $3), $4, $5)",
                               body.email, code_hash(a.pepper, body.email, code), s.login_code_ttl_min,
                               s.login_code_max_per_hour, s.login_max_failed_per_day)
    except asyncpg.PostgresError as e:
        if getattr(e, "sqlstate", None) == "IP429":
            raise HTTPException(429, "too many codes requested; try again later")
        if getattr(e, "sqlstate", None) == "IP423":
            raise HTTPException(*LOCKED)
        raise
    try:
        await a.mailer.send_login_code(body.email, code, s.login_code_ttl_min)
    except Exception:   # the code is stored; say so plainly rather than leak provider details
        log.exception("login code email failed")
        raise HTTPException(503, "the code could not be sent; try again in a minute")
    return {"sent": True}


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, a: AuthDeps = Depends(auth_deps)) -> SessionOut:
    pool = request.app.state.deps.db.api
    async with user_tx(pool, NO_USER) as conn:
        user_id = await conn.fetchval("SELECT auth_user_for_email($1)", body.email)
    if user_id is None:
        # Checked before the code is spent, so the same code can go to /auth/signup. Saying so is
        # safe here only because /auth/code answers the same for every email.
        raise HTTPException(404, "no_account")
    await _spend_code(request, a, body)
    async with user_tx(pool, user_id) as conn:
        return await _session(conn, a, user_id)


@router.post("/auth/signup", status_code=201)
async def signup(body: SignupIn, request: Request, a: AuthDeps = Depends(auth_deps)) -> SessionOut:
    today = datetime.now(ZoneInfo(body.timezone)).date()
    if body.birth_date > today or _age(body.birth_date, today) > MAX_AGE:
        raise HTTPException(422, "the birth date is in the future or more than 100 years ago; check it")
    if _age(body.birth_date, today) < 18:
        raise HTTPException(403, "Iron Path is for adults (18+) only")
    errors = {"IP401": (403, "the invite code is unknown, used or expired"),
              "IP403": (403, "Iron Path is for adults (18+) only"),
              "IP409": (409, "an account with this email exists; log in instead"),
              "IP410": (409, "the account with this email is being deleted, so the email cannot be used "
                             "for a new account until that is finished"),
              "IP422": (422, "the birth date is in the future or more than 100 years ago; check it")}
    pool = request.app.state.deps.db.api
    async with user_tx(pool, NO_USER) as conn:   # before the code is spent: a typo costs no new code
        if not await conn.fetchval("SELECT auth_invite_open($1)", invite_hash(body.invite_code)):
            raise HTTPException(*errors["IP401"])
        status = await conn.fetchval("SELECT auth_email_status($1)", body.email)   # auth_signup's own rule
        if status != "none":
            raise HTTPException(*errors["IP409" if status == "active" else "IP410"])
    await _spend_code(request, a, body)
    try:
        async with user_tx(pool, NO_USER) as conn:
            user_id = await conn.fetchval("SELECT auth_signup($1, $2, $3, $4, $5)", body.email,
                                          invite_hash(body.invite_code), body.birth_date, body.timezone,
                                          a.settings.privacy_policy_version)
            await conn.execute("SELECT set_config('app.user_id', $1, true)", str(user_id))
            return await _session(conn, a, user_id)
    except asyncpg.PostgresError as e:     # a race with another signup: the whole signup rolls back
        if getattr(e, "sqlstate", None) in errors:
            raise HTTPException(*errors[e.sqlstate])
        raise


def bearer(authorization: str | None) -> str | None:
    if authorization and authorization[:7].lower() == "bearer ":
        return authorization[7:].strip() or None
    return None


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, authorization: str | None = Header(default=None)) -> None:
    token = bearer(authorization)
    if token:
        async with user_tx(request.app.state.deps.db.api, NO_USER) as conn:
            await conn.execute("SELECT auth_end_session($1)", token_hash(token))
