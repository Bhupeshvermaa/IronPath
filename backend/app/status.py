"""Pipeline status events over a Redis stream per event (spec §1A: nothing unvalidated
reaches the screen). The SSE endpoint replays the stream from the start, so a client that
subscribes late still sees every status and the final payload."""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

from redis.asyncio import Redis
from redis.exceptions import TimeoutError as RedisTimeoutError

STATUSES = ("received", "facts_logged", "context_ready", "decided", "writing", "done", "error")
# The 'action' of an error status: the message is stored, so the client resends it with the same
# idempotency key, which replays the stored reply or runs the turn again (facts are never recorded twice).
RESEND = "resend_same_key"


# A follower gives up after this long with no new status. The longest quiet gap in a turn is the lock
# wait (30 s) plus S2, or S7 plus its repair; the turn keeps running, and a resend with the same key
# replays its reply once it is stored.
FOLLOW_IDLE_S = 120.0


class StatusBus:
    def __init__(self, redis: Redis, ttl_s: int = 3600, follow_idle_s: float = FOLLOW_IDLE_S) -> None:
        self.redis, self.ttl_s, self.follow_idle_s = redis, ttl_s, follow_idle_s

    def _key(self, event_id: str) -> str:
        return f"status:{event_id}"

    async def emit(self, event_id: str, status: str, payload: dict[str, Any] | None = None) -> None:
        assert status in STATUSES, status
        key = self._key(event_id)
        await self.redis.xadd(key, {"status": status, "payload": json.dumps(payload or {})}, maxlen=50)
        await self.redis.expire(key, self.ttl_s)

    async def follow(self, event_id: str, block_ms: int = 5_000) -> AsyncIterator[dict[str, Any]]:
        """Every status from the start, then keepalives until 'done' or 'error'. With nothing new for
        follow_idle_s it ends with an 'error' of its own (not stored), so no stream stays open forever."""
        key, last = self._key(event_id), "0-0"
        loop = asyncio.get_running_loop()
        quiet_since = loop.time()
        while True:
            if loop.time() - quiet_since >= self.follow_idle_s:
                yield {"status": "error", "payload": {
                    "error": "stream_timeout", "action": RESEND,
                    "message": "No reply yet. Your message is saved: send it again to get the reply."}}
                return
            block = max(1, min(block_ms, int((self.follow_idle_s - (loop.time() - quiet_since)) * 1000)))
            try:
                res = await self.redis.xread({key: last}, block=block, count=10)
            except RedisTimeoutError:
                res = None
            if not res:
                yield {"status": "keepalive", "payload": {}}
                continue
            quiet_since = loop.time()
            for _, entries in res:
                for entry_id, fields in entries:
                    last = entry_id
                    f = {(k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
                         for k, v in fields.items()}
                    item = {"status": f["status"], "payload": json.loads(f["payload"])}
                    yield item
                    if item["status"] in ("done", "error"):
                        return
