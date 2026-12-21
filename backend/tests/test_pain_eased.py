"""A referred pain "is getting worse" only while the last change in its score was upward (decided 21 Dec)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.domain.decide import DecideInputs, decide
from app.domain.health import active_pain, referral_reasons
from app.domain.validate import recommendation_violations
from app.llm.prompts import COACH_SYSTEM_PROMPT
from app.llm.provider import ProviderError, ScriptedProvider
from app.pipeline.compose import referral_line
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.stages import pain_referrals
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact

T0 = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
NOW = T0 + timedelta(days=1)
RISING, EASED = "is getting worse", "got worse at one point and hasn't gone away"


def told(*scores, region="knee", start=0, lineage=None):
    """Each score is a number, or (number or None, quality)."""
    out = []
    for i, s in enumerate(scores, start):
        n, quality = s if isinstance(s, tuple) else (s, None)
        out.append(dict(id=f"{region}-{i}", region=region, intensity=n, quality=quality, movements=[], lineage=lineage,
                        told_at=T0 + timedelta(minutes=i), onset=None, message=f"m{i}"))
    return out


def lines(reports, now=NOW):
    refs = pain_referrals(active_pain(reports, []), now)
    if not refs:
        return []
    d = next(d for d in decide(DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=refs))
             if d.domain == "referral")
    return [s for s in referral_line(d).split(" The pain") if s]


@pytest.mark.parametrize("scores, says", [
    ([5, 7], RISING), ([5, 7, 7], RISING), ([5, 7, 4], EASED), ([5, 7, 4, 4], EASED), ([5, 7, 5, 6], RISING),
    ([5, 7, 5, 6, 4], EASED), ([7, 5, 6, 5], EASED),
    ([(3, "sharp"), 5, 2], EASED), ([(3, "sharp"), 2, 3], RISING), ([(3, "sharp"), 2, 3, 2], EASED),      # sharp, low score
    ([(3, "sharp"), 2, 3, 2, 2], EASED),
    ([5, 7, 4, (None, "sharp")], EASED), ([5, 7, (None, "dull")], RISING),               # no score: no change
])
def test_the_wording_follows_the_last_change(scores, says):
    [line] = lines(told(*scores))
    assert says in line and "please have a physiotherapist or doctor look at it" in line
    assert (EASED if says == RISING else RISING) not in line


@pytest.mark.parametrize("scores", [[5, 7, 1], [7, 5], [5, 5], [5, 7, 1, 5]])
def test_no_referral_when_it_ended_or_never_got_worse(scores):
    assert lines(told(*scores)) == []


def test_lasting_and_eased():
    [line] = lines(told(5, 7, 4), T0 + timedelta(days=9))
    assert "has lasted more than a week and got worse at one point, so please" in line
    [line] = lines(told(5, 4), T0 + timedelta(days=9))
    assert "has lasted more than a week, so please" in line and "worse" not in line


def test_two_pains_in_one_body_part_must_both_ease():
    both = told(5, 7, 4, lineage="A") + told(5, 7, start=9)
    assert RISING in lines(both)[0]
    assert EASED in lines(both + told(4, start=20))[0]
    steady = told(5, 5, lineage="A") + told(6, 7, 6, start=9)          # one that never got worse does not count
    assert EASED in lines(steady)[0]


def test_the_note_reaches_the_model_and_never_costs_a_draft():
    refs = pain_referrals(active_pain(told(5, 7, 4), []), NOW)
    assert refs[0]["reasons"] == ["worse"] and refs[0]["eased"] is True
    assert "eased" not in pain_referrals(active_pain(told(5, 7), []), NOW)[0]
    ds = [d.as_dict() for d in decide(DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=refs))]
    [change] = next(d for d in ds if d["domain"] == "referral")["proposed_changes"]
    assert change["eased"] is True
    for payload in (change, {k: v for k, v in change.items() if k != "eased"}):
        rec = {"domain": "referral", "type": "referral", "payload": payload, "rationale": "knee", "based_on": ["f_1"]}
        assert recommendation_violations(rec, ds) == []
    assert referral_reasons({"since": T0, "worse": True}, NOW) == ["worse"]
    assert "never say it is getting worse" in " ".join(COACH_SYSTEM_PROMPT.split())


@needs_db
async def test_in_a_chat(db, redis, settings):
    uid = await make_user(db, "Asia/Kolkata")
    outs = []
    for i, n in enumerate((5, 7, 4)):
        text = f"knee is {n}/10"
        ex = extraction(["general"], [fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": n}, text)])
        p = ScriptedProvider(fast=[ex], reasoning=[ProviderError("down")])
        outs.append(await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                        uid, text, f"k-{i}"))
    assert RISING in outs[1]["message_markdown"] and EASED in outs[2]["message_markdown"]
    async with user_tx(db.engine, uid) as c:
        rows = await c.fetch("SELECT payload FROM recommendations WHERE user_id = $1 AND rec_type = 'referral' "
                             "AND status = 'active'", uid)
    assert len(rows) == 1
    payload = rows[0]["payload"]
    assert (json.loads(payload) if isinstance(payload, str) else payload)["eased"] is True
