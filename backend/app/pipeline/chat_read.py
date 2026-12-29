"""What today's facts let a stored chat message say (domain/chat_history.py): the one reader for GET /coach/history and for a
reply that is sent again under its own key."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import asyncpg

from ..domain.chat_history import shown_message, shown_reply
from .plan_facts import Shown, started_target


@dataclass(frozen=True)
class Readable:
    supportive: bool
    part: Shown
    weighed: frozenset[UUID]        # user messages a body weight was stored from
    weights: frozenset[str]         # stored body weights among the receipts

    def message(self, id: UUID, text: str) -> str | None:
        return shown_message(text, supportive=self.supportive, weighed=id in self.weighed)

    def reply(self, stored: dict[str, Any]) -> dict[str, Any]:
        return shown_reply(stored, supportive=self.supportive, part=self.part, weights=self.weights)


async def readable(conn: asyncpg.Connection, user: UUID, messages: list[UUID], replies: list[dict[str, Any]]) -> Readable:
    supportive = bool(await conn.fetchval("SELECT nutrition_mode = 'supportive' FROM users WHERE id = $1", user))
    started = await started_target(conn, user)
    weighed: set[UUID] = set()
    weights: set[str] = set()
    if supportive:                  # also those corrected or removed since
        saved = [str(r["id"]) for p in replies for r in p.get("receipts") or [] if r.get("id")]
        for r in await conn.fetch("SELECT id, source_message_id FROM measurements WHERE user_id = $1 AND metric = 'body_weight' "
                                  "AND (source_message_id = ANY($2::uuid[]) OR id::text = ANY($3::text[]))", user, messages, saved):
            weights.add(str(r["id"]))
            if r["source_message_id"]:
                weighed.add(r["source_message_id"])
    return Readable(supportive, started[1] if started else "all", frozenset(weighed), frozenset(weights))
