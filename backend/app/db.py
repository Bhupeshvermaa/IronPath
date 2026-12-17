"""Two connection pools, one per database role, and a per-user transaction helper.

The service logs in as its own user and each pool runs SET ROLE once per connection:
  api    -> app_api       (forms, corrections, Confirm, plan acceptance)
  engine -> coach_engine  (the pipeline; cannot INSERT into fact tables)
Every query runs inside user_tx(), which sets app.user_id for row-level security.
"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import AsyncIterator
from uuid import UUID

import asyncpg


async def _init_conn(conn: asyncpg.Connection, role: str) -> None:
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    await conn.set_type_codec("json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    await conn.execute(f"SET ROLE {role}")


class Database:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.api: asyncpg.Pool | None = None
        self.engine: asyncpg.Pool | None = None

    async def connect(self, min_size: int = 1, max_size: int = 10) -> None:
        self.api = await asyncpg.create_pool(self.dsn, min_size=min_size, max_size=max_size,
                                             init=lambda c: _init_conn(c, "app_api"))
        self.engine = await asyncpg.create_pool(self.dsn, min_size=min_size, max_size=max_size,
                                                init=lambda c: _init_conn(c, "coach_engine"))

    async def close(self) -> None:
        for p in (self.api, self.engine):
            if p is not None:
                await p.close()


@asynccontextmanager
async def user_tx(pool: asyncpg.Pool, user_id: UUID | str) -> AsyncIterator[asyncpg.Connection]:
    """A short transaction scoped to one user (RLS via app.user_id)."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT set_config('app.user_id', $1, true)", str(user_id))
            yield conn
