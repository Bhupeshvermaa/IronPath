"""A walk is never lost: S2's activity and effort words are put into the database's, and missing minutes are asked for
(decided 21 Dec). † Word lists: a row here for every change."""
from __future__ import annotations

import pytest

from app.domain import cardio
from app.llm.provider import ProviderError, ScriptedProvider
from app.pipeline import orchestrator
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import extraction, fact

Q = cardio.minutes_question


@pytest.mark.parametrize("word, span, want", [
    ("walking", "walking for 30 minutes", "walk"), ("walk", "30 min brisk walk", "walk"), ("stroll", "a stroll", "walk"),
    ("incline_walk", "20 min", "incline_walk"), ("walk", "incline walk 20 min", "incline_walk"), ("jogging", "jogged 2 km", "run"),
    ("running", "ran 30 min", "run"), ("run", "went for a run", "run"), ("bike", "bike 40 min", "cycle"), ("spin class", "spin class", "cycle"),
    ("cycling", "cycled to work", "cycle"), ("swimming", "swam 20 min", "swim"), ("elliptical", "elliptical 15", "cross_trainer"),
    ("cross trainer", "15 minutes", "cross_trainer"), ("stairmaster", "stairmaster 10 min", "stair"), ("stairs", "did stairs", "stair"),
    ("badminton", "played badminton for an hour", "other"), ("dancing", "danced", "other"), (None, "30 minutes of cardio", "other"),
    ("walk", "40 minutes on the treadmill", "other"), ("walk", "walked on the treadmill", "walk"),       # not guessed
    ("run", "ran and walked for 30 min", "other"), ("run", "did 5k", "run"), ("other", "walked", "walk"), (["walk"], "x", "walk"),
])
def test_the_activity(word, span, want):
    assert cardio.activity(word, span, span) == want


@pytest.mark.parametrize("asked, text, word, want", [
    (Q("walk"), "30", None, "walk"), (Q("walk"), "about 30 minutes", "other", "walk"), (Q("cycle"), "it was half an hour", "walk", "cycle"),
    (Q("incline_walk"), "20 mins", None, "incline_walk"), (Q("other"), "45", None, "other"),
    (Q("walk"), "played badminton for 30 minutes", "badminton", "other"), (Q("walk"), "ran 20 minutes", "run", "run"),
    ("How was it?", "30 minutes", "run", "run"),
])
def test_a_bare_answer_is_about_the_activity_asked_about(asked, text, word, want):
    assert cardio.activity(word, text, text, asked) == want


def test_every_question_leads_back_to_its_activity():
    assert all(cardio.is_minutes_question(Q(k)) and cardio.activity(None, "30", "30", f"Got it.\n\n{Q(k)}") == k for k in cardio.LABELS)


@pytest.mark.parametrize("word, want", [("easy", "easy"), ("light", "easy"), ("Medium", "moderate"), ("vigorous", "hard"),
                                        ("brisk", None), (None, None), ("easy to hard", None), (3, None)])
def test_the_effort(word, want):
    assert cardio.effort(word) == want


@pytest.mark.parametrize("text, tells", [
    ("walked 30 minutes", True), ("30", True), ("30min walk", True), ("half an hour", True), ("an hour", True), ("thirty minutes", True),
    ("hour and a half", True), ("walked 5 km in 40", True), ("walked from 6 to 7pm", True), ("a couple of hours", True),
    ("went for a walk", False), ("walked 5 km", False), ("8000 steps", False), ("walked at 7:30", False), ("ran 5k", False),
    ("walked for hours", False), ("walked at 7 pm", False), ("a quick one", False), ("3rd walk", False),
])
def test_a_time_the_user_gave(text, tells):
    assert cardio.tells_a_time(text) is tells


@pytest.mark.parametrize("value, want", [(30, 30), ("30", 30), ("30 min", 30), (45.5, 45.5), (0, None), (-5, None), (2000, None),
                                         ("1 hour", None), (None, None), (True, None)])
def test_the_minutes(value, want):
    assert cardio.minutes(value, "walked 30 minutes", "walked 30 minutes", True) == want


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, key, text, *facts):
        p = ScriptedProvider(fast=[extraction(["general"], list(facts))], reasoning=[ProviderError("down")])
        return await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings), uid, text, key)
    return _tell


@pytest.fixture
async def uid(db):
    return await make_user(db, "Asia/Kolkata")


async def stored(owner, uid):
    return [tuple(r) for r in await owner.fetch("SELECT modality, duration_min::int, intensity, source_span FROM cardio_sessions "
                                                "WHERE user_id = $1 ORDER BY recorded_at, modality", uid)]


def session(span, modality=None, minutes=None, **more):
    return fact("cardio_sessions", {"modality": modality, "duration_min": minutes, **more}, span)


@needs_db
@pytest.mark.parametrize("text, given, want", [
    ("Walking for 30 minutes", {"modality": "walking", "minutes": 30}, ("walk", 30, None)),
    ("30 min brisk walk", {"modality": "walk", "minutes": 30, "intensity": "brisk"}, ("walk", 30, None)),
    ("easy run, 20 min", {"modality": "jog", "minutes": "20 min", "intensity": "light"}, ("run", 20, "easy")),
    ("Played badminton for an hour", {"modality": "badminton", "minutes": 60}, ("other", 60, None)),
])
async def test_a_session_is_stored(tell, uid, owner, text, given, want):
    out = await tell(uid, "k-1", text, session(text, **given))
    assert out["question"] is None and await stored(owner, uid) == [(*want, text)]


@needs_db
@pytest.mark.parametrize("made_up", [None, 30])
async def test_missing_minutes_are_asked_for_and_the_answer_is_stored(tell, uid, owner, made_up):
    out = await tell(uid, "k-1", "Went for a walk", session("Went for a walk", "walk", made_up))
    assert out["question"] == Q("walk") and await stored(owner, uid) == []
    await tell(uid, "k-2", "30", session("30", None, 30))
    assert await stored(owner, uid) == [("walk", 30, None, "30")]


@needs_db
async def test_yesterday_stays_yesterday(tell, uid, owner):
    await tell(uid, "k-1", "walked 30 minutes yesterday", session("walked 30 minutes yesterday", "walking", 30,
                                                                 started_at="2026-12-20T18:00:00+05:30"))
    day = await owner.fetchval("SELECT (started_at AT TIME ZONE 'Asia/Kolkata')::date::text FROM cardio_sessions WHERE user_id = $1", uid)
    assert day == "2026-12-20"


@needs_db
async def test_two_activities_each_need_their_own_minutes(tell, uid, owner):
    text = "ran 20 minutes and went for a swim"
    out = await tell(uid, "k-1", text, session("ran 20 minutes", "run", 20), session("went for a swim", "swim", 20))
    assert [r[0] for r in await stored(owner, uid)] == ["run"] and out["question"] == Q("swim")


@needs_db
async def test_a_message_sent_twice_is_one_session(tell, uid, owner):
    for _ in range(2):
        await tell(uid, "k-1", "walked 30 minutes", session("walked 30 minutes", "walking", 30))
    assert len(await stored(owner, uid)) == 1


@needs_db
async def test_a_resend_that_reads_no_minutes_keeps_the_stored_session(tell, uid, owner, monkeypatch):
    """The first run died after S3; the retry's reading left the minutes out: nothing is asked, nothing changes."""
    async def killed(*a, **k):
        raise RuntimeError("killed after S3")
    with monkeypatch.context() as m:
        m.setattr(orchestrator, "build_packet", killed)
        with pytest.raises(RuntimeError):
            await tell(uid, "k-1", "walked 30 minutes", session("walked 30 minutes", "walk", 30))
    out = await tell(uid, "k-1", "walked 30 minutes", session("walked 30 minutes", "walk", None))
    assert out["question"] is None and len(out["receipts"]) == 1 and len(await stored(owner, uid)) == 1


@needs_db
async def test_asking_for_the_minutes_brings_the_pain_advice(tell, uid):
    pain = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": 5}, "knee 5/10")
    await tell(uid, "k-1", "knee 5/10", pain)
    assert "swap them" in (await tell(uid, "k-2", "Went for a walk", session("Went for a walk", "walk")))["message_markdown"]


@needs_db
@pytest.mark.parametrize("answer, level", [("10 minutes", "none"), ("10", "red")])
async def test_a_bare_ten_with_a_pain_active_still_stops_training(tell, uid, answer, level):
    """The 9-or-10 rule is unchanged: the question shows an answer with its unit instead."""
    await tell(uid, "k-1", "knee 5/10", fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": 5}, "knee 5/10"))
    await tell(uid, "k-2", "Went for a walk", session("Went for a walk", "walk"))
    assert (await tell(uid, "k-3", answer, session(answer, "walk", 10)))["safety_level"] == level


@needs_db
async def test_a_nine_answers_the_score_question_of_a_fixed_reply(tell, uid, db, redis, settings):
    """A fixed reply is stored with the role `template`: its question was forgotten, so with S2 down a bare 9 was missed."""
    pain = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": 3}, "my knee hurts")      # a made-up 3
    out = await tell(uid, "k-1", "my knee hurts", pain)
    assert out["question"] == "How bad is the pain in your knee, from 0 to 10?"
    p = ScriptedProvider(fast=[ProviderError("down")], reasoning=[ProviderError("down")])
    out = await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings), uid, "9", "k-2")
    assert out["safety_level"] == "red"


@needs_db
async def test_chat_never_stores_a_logger_field(tell, uid, owner):
    """S3 keeps only cardio.CHAT_FIELDS (0030): a note, a key or a workout session is the logger's alone."""
    text = "walked 30 minutes"
    await tell(uid, "k-1", text, session(text, "walk", 30, notes_enc="\\x41", idempotency_key="phone-key-1",
                                         workout_session_id="00000000-0000-0000-0000-000000000001"))
    row = await owner.fetchrow("SELECT notes_enc, idempotency_key, workout_session_id FROM cardio_sessions WHERE user_id = $1", uid)
    assert row is not None and tuple(row) == (None, None, None)
