"""Pipeline status events over a Redis stream per event (spec §1A: nothing unvalidated
reaches the screen). The SSE endpoint replays the stream from the start, so a client that
subscribes late still sees every status and the final payload."""
from __future__ import annotations

import json
from typing import Any, AsyncIterator

from redis.asyncio import Redis
from redis.exceptions import TimeoutError as RedisTimeoutError

STATUSES = ("received", "facts_logged", "context_ready", "decided", "writing", "done", "error")


class StatusBus:
    def __init__(self, redis: Redis, ttl_s: int = 3600) -> None:
        self.redis, self.ttl_s = redis, ttl_s

    def _key(self, event_id: str) -> str:
        return f"status:{event_id}"

    async def emit(self, event_id: str, status: str, payload: dict[str, Any] | None = None) -> None:
        assert status in STATUSES, status
        key = self._key(event_id)
        await self.redis.xadd(key, {"status": status, "payload": json.dumps(payload or {})}, maxlen=50)
        await self.redis.expire(key, self.ttl_s)

    async def follow(self, event_id: str, block_ms: int = 5_000) -> AsyncIterator[dict[str, Any]]:
        key, last = self._key(event_id), "0-0"
        while True:
            try:
                res = await self.redis.xread({key: last}, block=block_ms, count=10)
            except RedisTimeoutError:
                yield {"status": "keepalive", "payload": {}}
                continue
            if not res:
                yield {"status": "keepalive", "payload": {}}
                continue
            for _, entries in res:
                for entry_id, fields in entries:
                    last = entry_id
                    f = {(k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
                         for k, v in fields.items()}
                    item = {"status": f["status"], "payload": json.loads(f["payload"])}
                    yield item
                    if item["status"] in ("done", "error"):
                        return
