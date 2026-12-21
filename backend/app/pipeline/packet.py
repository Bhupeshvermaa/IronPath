"""The context packet (spec §1C) and its per-turn alias map.

Models copy short ids (f_1, r_1, e_1) far more reliably than UUIDs. The alias map never
leaves the server; S8 resolves every alias back to its UUID before anything is written.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..domain.validate import PacketView

PREFIX = {"FACT": "f", "REC": "r", "EST": "e"}


def _whole(x: Any) -> Any:
    """4.0 as 4 for the model, which otherwise writes "4.0 hours"."""
    if isinstance(x, float) and x.is_integer():
        return int(x)
    if isinstance(x, dict):
        return {k: _whole(v) for k, v in x.items()}
    return [_whole(v) for v in x] if isinstance(x, (list, tuple)) else x


@dataclass
class Packet:
    user: dict[str, Any]
    intents: list[str]
    safety: dict[str, Any]
    items: list[dict[str, Any]] = field(default_factory=list)
    computed: dict[str, Any] = field(default_factory=dict)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    pending_clarifications: list[str] = field(default_factory=list)
    pending_confirmations: list[dict[str, Any]] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    recent_turns: list[dict[str, str]] = field(default_factory=list)
    # server-side only
    pain_active: bool = False                          # S5 found a pain that still flags (S8 check 19)
    alias_map: dict[str, str] = field(default_factory=dict)
    guards: dict[str, Any] = field(default_factory=dict)
    _counters: dict[str, int] = field(default_factory=lambda: {"f": 0, "r": 0, "e": 0})
    _by_uuid: dict[str, str] = field(default_factory=dict)

    def add(self, kind: str, uuid: Any, type_: str, value: Any, **extra: Any) -> str:
        u = str(uuid)
        if u in self._by_uuid:
            return self._by_uuid[u]
        p = PREFIX[kind]
        self._counters[p] += 1
        alias = f"{p}_{self._counters[p]}"
        self.alias_map[alias] = u
        self._by_uuid[u] = alias
        self.items.append({"id": alias, "kind": kind, "type": type_, "value": value,
                           **{k: v for k, v in extra.items() if v is not None}})
        return alias

    def add_derived(self, type_: str, value: Any, **extra: Any) -> str:
        """Derived aggregates (trends, counts) are recomputed from facts, never stored (spec §0).
        They get a d_ alias so the model can cite them; it resolves to 'derived:<type>'."""
        self._counters.setdefault("d", 0)
        self._counters["d"] += 1
        alias = f"d_{self._counters['d']}"
        self.alias_map[alias] = f"derived:{type_}"
        self.items.append({"id": alias, "kind": "DERIVED", "type": type_, "value": value,
                           **{k: v for k, v in extra.items() if v is not None}})
        return alias

    def add_rule(self, domain: str, change: dict[str, Any]) -> str:
        """A change the rules engine decided this turn (S6). Its numbers are prescriptions the model
        may state and must cite; the p_ alias resolves to 'rule:<domain>:<type>', never a stored row."""
        self._counters.setdefault("p", 0)
        self._counters["p"] += 1
        alias = f"p_{self._counters['p']}"
        self.alias_map[alias] = f"rule:{domain}:{change.get('type')}"
        self.items.append({"id": alias, "kind": "RULE", "type": change.get("type"), "domain": domain,
                           "value": {k: v for k, v in change.items() if k != "type"}})
        return alias

    def add_food(self, uuid: Any, value: dict[str, Any]) -> str:
        """Reference values for a food (the foods table). Not something the user ate and not a row about
        them, so the n_ alias resolves to 'food:<uuid>' and stays out of stored_ids()."""
        self._counters.setdefault("n", 0)
        self._counters["n"] += 1
        alias = f"n_{self._counters['n']}"
        self.alias_map[alias] = f"food:{uuid}"
        self.items.append({"id": alias, "kind": "FOOD", "type": "food_reference", "value": value})
        return alias

    def stored_ids(self) -> list[str]:
        """UUIDs of stored rows only (derived:, rule: and food: aliases are not rows about the user)."""
        return [u for u in self.alias_map.values() if ":" not in u]

    def alias_of(self, uuid: Any) -> str | None:
        return self._by_uuid.get(str(uuid))

    def for_model(self) -> dict[str, Any]:
        return _whole({
            "packet_version": "1.1", "user": self.user, "intents": self.intents, "safety": self.safety,
            "items": self.items, "computed": self.computed, "decisions": self.decisions,
            "pending_clarifications": self.pending_clarifications,
            "pending_confirmations": [{"kind": p["kind"], "summary": p.get("summary")} for p in self.pending_confirmations],
            "unknowns": self.unknowns, "recent_turns": self.recent_turns,
        })

    def view(self) -> PacketView:
        return PacketView(
            items={i["id"]: i for i in self.items},
            alias_map=dict(self.alias_map),
            decisions=self.decisions,
            pending_clarification=self.pending_clarifications[0] if self.pending_clarifications else None,
            safety_hold=bool(self.safety.get("holds")),
            kcal_floor=self.guards.get("kcal_floor"),
            excluded_foods=set(self.guards.get("excluded_foods", ())),
            allergies=set(self.guards.get("allergies", ())),
            diet_patterns=set(self.guards.get("diet_patterns", ())),
            unavailable_exercises=set(self.guards.get("unavailable_exercises", ())),
            supportive=self.supportive,
            pain_active=self.pain_active,
            targets_hidden=self.user.get("targets_hidden"),
            hidden_kcal=set(self.guards.get("hidden_kcal", ())),
            pending_cards={p["kind"] for p in self.pending_confirmations},
        )

    @property
    def supportive(self) -> bool:
        """users.nutrition_mode is supportive, or becomes so this turn (retrieve.build_packet)."""
        return self.user.get("nutrition_mode") == "supportive"
