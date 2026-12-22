"""Pilot authentication: email one-time codes, invite-only signup, revocable bearer sessions.

The database stores hashes only (db/migrations/0011_auth.sql). A one-time code has 6 digits,
so it is hashed with HMAC-SHA256 and a server pepper (AUTH_PEPPER): a copy of the table alone
cannot be brute-forced. Session tokens and invite codes are long random strings, so SHA-256 is
enough for them.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

from cryptography.fernet import Fernet

from .config import Settings, environment_name

log = logging.getLogger("ironpath")


def new_login_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def new_invite_code() -> str:
    """Easy to read aloud or type: 12 characters from an alphabet without 0/O or 1/I/L."""
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(12))
    return "-".join(raw[i:i + 4] for i in range(0, 12, 4))


def code_hash(pepper: bytes, email: str, code: str) -> bytes:
    return hmac.new(pepper, f"{email.strip().lower()}:{code.strip()}".encode(), hashlib.sha256).digest()


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def normalise_invite(code: str) -> str:
    """Any case, spacing or dashes: 'abcd efgh-jkmn', 'ABCDEFGHJKMN' -> 'ABCD-EFGH-JKMN', the form
    invites are created (and hashed) in. Anything that is not 12 characters is left without
    separators; it matches no invite."""
    raw = re.sub(r"[^0-9A-Z]", "", code.upper())
    return "-".join(raw[i:i + 4] for i in range(0, 12, 4)) if len(raw) == 12 else raw


def invite_hash(code: str) -> bytes:
    return hashlib.sha256(normalise_invite(code).encode()).digest()


class EmailSender(Protocol):
    async def send_login_code(self, to: str, code: str, minutes: int) -> None: ...


def _login_message(sender: str, to: str, code: str, minutes: int) -> EmailMessage:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, to, f"Your Iron Path code: {code}"
    m.set_content(f"Your Iron Path sign-in code is {code}. It expires in {minutes} minutes.\n\n"
                  "If you did not ask for it, you can ignore this email.")
    return m


@dataclass
class SmtpSender:
    """Any SMTP provider (STARTTLS on the given port). Standard library only."""
    host: str
    port: int
    user: str
    password: str
    sender: str

    def _send(self, msg: EmailMessage) -> None:
        with smtplib.SMTP(self.host, self.port, timeout=15) as s:
            s.starttls(context=ssl.create_default_context())     # verifies the certificate and host name
            if self.user:
                s.login(self.user, self.password)
            s.send_message(msg)

    async def send_login_code(self, to: str, code: str, minutes: int) -> None:
        await asyncio.to_thread(self._send, _login_message(self.sender, to, code, minutes))


class LogSender:
    """Development only (IRONPATH_DEV_AUTH=1 and no SMTP_HOST): the code goes to the server log."""

    async def send_login_code(self, to: str, code: str, minutes: int) -> None:
        log.warning("DEV login code for %s: %s (valid %d min; no SMTP configured)", to, code, minutes)


def make_sender(s: Settings) -> EmailSender:
    if s.smtp_host:
        return SmtpSender(s.smtp_host, s.smtp_port, s.smtp_user, s.smtp_password, s.smtp_from)
    return LogSender()


def startup_problems(s: Settings, provider_kind: str) -> list[str]:
    """Reasons the server must not start. Values are never included, only setting names."""
    problems = []
    prod = environment_name(s.environment) == "production"
    if prod and s.dev_auth:
        problems.append("IRONPATH_DEV_AUTH=1 is not allowed with IRONPATH_ENV=production")
    if not s.smtp_host and not s.dev_auth:
        problems.append("SMTP_HOST is not set, so login codes cannot be sent (dev: set IRONPATH_DEV_AUTH=1)")
    if s.smtp_host and not s.smtp_from:
        problems.append("SMTP_FROM is not set")
    if not s.auth_pepper and not s.dev_auth:
        problems.append("AUTH_PEPPER is not set (run scripts/gen_secrets.py)")
    elif s.auth_pepper and len(s.auth_pepper) < 32:
        problems.append("AUTH_PEPPER is too short (run scripts/gen_secrets.py)")
    # Health notes are encrypted at the application layer (spec §2). Without a key S3 would
    # have to drop them, so any real model (or production) needs one.
    if s.fernet_key:
        try:
            Fernet(s.fernet_key.encode())
        except (ValueError, TypeError):
            problems.append("FERNET_KEY is not a valid Fernet key (run scripts/gen_secrets.py)")
    elif prod or provider_kind != "dev":
        problems.append(f"FERNET_KEY is not set; it is required with IRONPATH_LLM={provider_kind}"
                        + (" and IRONPATH_ENV=production" if prod else ""))
    for origin in s.cors_origins:
        local = re.match(r"https?://(?:localhost|[^/]*\.localhost|127\.[\d.]+|0\.0\.0\.0)(?::|$)", origin)
        if not re.fullmatch(r"https?://[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::\d{1,5})?", origin):
            problems.append("IRONPATH_CORS_ORIGINS must list origins like https://app.example.com: lowercase, no path, no "
                            "trailing slash, never *")
        elif prod and (local or not origin.startswith("https://")):
            problems.append("IRONPATH_CORS_ORIGINS may hold only https:// origins that are not local with IRONPATH_ENV=production")
    return list(dict.fromkeys(problems))


def startup_warnings(s: Settings) -> list[str]:
    """Settings that are allowed but unsafe outside one developer's machine (log them loudly)."""
    warnings = []
    if s.dev_auth:
        warnings.append("IRONPATH_DEV_AUTH=1: the X-User-Id header is accepted as ANY user without a login"
                        + ("" if s.smtp_host else ", and login codes are written to the server log")
                        + f" (IRONPATH_ENV={s.environment}). Never let anyone else reach this server.")
    return warnings


def pepper_bytes(s: Settings) -> bytes:
    """The configured pepper, or (dev only, enforced by startup_problems) a random one for this
    process: codes then stop working on restart, which is harmless in development."""
    if s.auth_pepper:
        return s.auth_pepper.encode()
    log.warning("AUTH_PEPPER is not set; using a random one for this dev process")
    return secrets.token_bytes(32)


@dataclass
class AuthDeps:
    settings: Settings
    pepper: bytes
    mailer: EmailSender
