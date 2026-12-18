"""Create single-use pilot invite codes (signup needs one). Run as the schema owner.

Usage (from backend/):
  ADMIN_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/ironpath \\
    .venv/bin/python scripts/create_invite.py "tester 03" [--days 14] [--count 1]

Prints each code once; only its hash is stored, so a lost code cannot be recovered (make another).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.auth import invite_hash, new_invite_code  # noqa: E402


async def create(dsn: str, note: str, days: int, count: int) -> list[tuple[str, object]]:
    conn = await asyncpg.connect(dsn)
    try:
        out = []
        for _ in range(count):
            code = new_invite_code()
            expires = await conn.fetchval("SELECT auth_create_invite($1, make_interval(days => $2), $3)",
                                          invite_hash(code), days, note)
            out.append((code, expires))
        return out
    finally:
        await conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("note", help="who the invite is for (stored, never shown to users)")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--count", type=int, default=1)
    args = ap.parse_args()
    dsn = os.environ.get("ADMIN_DATABASE_URL")
    if not dsn:
        sys.exit("ADMIN_DATABASE_URL is not set (the schema owner's connection string)")
    for code, expires in asyncio.run(create(dsn, args.note, args.days, args.count)):
        print(f"{code}  (expires {expires:%d %b %Y %H:%M %Z})")
