"""Per-user pipeline lock in Redis (spec §1A loop rules).

SET NX with an owner token and a 45 s TTL, renewed every 15 s by an atomic Lua script that
extends the lock only while the token still matches, released by compare-and-delete.
The lock prevents most overlap; Postgres conditional writes in S9 are the real guarantee.
"""
from __future__ import annotations

import asyncio
import secrets
from contextlib import asynccontextmanager
from typing import AsyncIterator

from redis.asyncio import Redis

RENEW = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
return 0
"""
RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""


class LockBusy(RuntimeError):
    pass


class UserLock:
    def __init__(self, redis: Redis, user_id: str, ttl_ms: int, renew_s: float) -> None:
        self.redis, self.key = redis, f"lock:user:{user_id}"
        self.ttl_ms, self.renew_s = ttl_ms, renew_s
        self.token = secrets.token_hex(16)
        self.lost = False
        self._task: asyncio.Task | None = None

    async def acquire(self, wait_s: float) -> None:
        deadline = asyncio.get_running_loop().time() + wait_s
        while not await self.redis.set(self.key, self.token, nx=True, px=self.ttl_ms):
            if asyncio.get_running_loop().time() > deadline:
                raise LockBusy(self.key)
            await asyncio.sleep(0.1)
        self._task = asyncio.create_task(self._heartbeat())

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(self.renew_s)
            if not await self.redis.eval(RENEW, 1, self.key, self.token, self.ttl_ms):
                self.lost = True
                return

    async def still_held(self) -> bool:
        return not self.lost and (await self.redis.get(self.key)) in (self.token, self.token.encode())

    async def release(self) -> None:
        if self._task:
            self._task.cancel()
        await self.redis.eval(RELEASE, 1, self.key, self.token)


@asynccontextmanager
async def user_lock(redis: Redis, user_id: str, ttl_ms: int, renew_s: float, wait_s: float) -> AsyncIterator[UserLock]:
    lock = UserLock(redis, user_id, ttl_ms, renew_s)
    await lock.acquire(wait_s)
    try:
        yield lock
    finally:
        await lock.release()
