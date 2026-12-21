"""The server's waiting question is put in the draft by the server: a good draft is never rejected for leaving it out
(decided 21 Dec; live, S8 rejected two good drafts for it). Every other check still reads the draft."""
from __future__ import annotations

import json

import pytest

from app.domain.cardio import minutes_question
from app.domain.validate import PacketView, validate
from app.llm.provider import ProviderError, ScriptedProvider
from app.pipeline import compose
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.stages import (UNCLEAR_PAIN_QUESTION, UNREAD_QUESTION, WELLNESS_QUESTIONS, WHERE_QUESTION,
                                 plain_score_question)
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import extraction, fact, grounded_composer

Q = "How well did you sleep, from 1 to 5?"


def draft(message, question=None, claims=()):
    return {"message_markdown": message, "question": question, "claims": list(claims)}


@pytest.mark.parametrize("question", [None, "", "How did you sleep?", "What is your goal?", Q, Q.lower()])
def test_the_question_field_is_always_the_servers(question):
    out = compose.with_server_question(draft("Rest today.", question), Q)
    assert out == draft("Rest today.", Q)


@pytest.mark.parametrize("question", [None, "What is your goal?"])
def test_with_no_question_waiting_nothing_changes(question):
    d = draft(f"Rest today. {Q}", question)
    assert compose.with_server_question(d, None) == d


@pytest.mark.parametrize("message, left", [
    (f"Rest today. {Q}", "Rest today."), (f"Rest today.\n\n{Q}", "Rest today."), (f"{Q} Rest today.", "Rest today."),
    (f"Rest today.\n\n**{Q}**", "Rest today."), (f"Rest today. {Q.upper()} Eat well.", "Rest today. Eat well."),
    (f"Rest today.\n\n{Q}\n\nEat well.", "Rest today.\n\nEat well."), (f"Rest today. {Q} {Q}", "Rest today."),
    ("Rest today. How well did you  sleep,\nfrom 1 to 5?", "Rest today."),
    # not a whole sentence, or reworded: left as it is
    (f"Quick question: {Q}", f"Quick question: {Q}"), ("Rest today. How did you sleep?", "Rest today. How did you sleep?"),
    (Q, "One quick question."), (f"**{Q}**", "One quick question."), ("", ""),   # nothing else in it: never empty, never twice
])
def test_an_exact_copy_in_the_message_is_taken_out(message, left):
    assert compose.with_server_question(draft(message), Q)["message_markdown"] == left


WALK = minutes_question("walk")
ASKED = "How many minutes was your walk"


def judged(message, pending=WALK, claims=()):
    d = {"message_markdown": message, "decisions": [], "recommendations": [], "claims": list(claims), "question": pending,
         "next_action": {"label": "Log walk duration", "type": "reply"}}
    d = compose.with_server_question(d, pending)
    return d, validate(d, PacketView(items={}, alias_map={}, decisions=[], pending_clarification=pending)).violations


@pytest.mark.parametrize("message, left", [
    (WALK, "One quick question."), (f"**{WALK}**", "One quick question."), (f"Thanks! {WALK}", "Thanks!"),
    (f"Thanks! {ASKED}? For example, “20 minutes”.", "Thanks!"), (f"Thanks! {ASKED}? For example, '20 minutes'.", "Thanks!"),
    (f"Thanks! {ASKED}? For example, 20 minutes.", "Thanks!"), (f'Thanks! {ASKED}? For example, "20 minutes."', "Thanks!"),
    (f'Thanks! {ASKED}? For example "20 minutes"', "Thanks!"), (f'Thanks! {ASKED}? (For example, "20 minutes".)', "Thanks!"),
    (f'Thanks! {ASKED} (for example, "20 minutes")?', "Thanks!"), (f"Thanks! {ASKED}, for example, 20 minutes?", "Thanks!"),
    (f"Thanks! {ASKED} (e.g. 20 minutes)?", "Thanks!"), (f"Thanks! {ASKED}?", "Thanks!"), (f"Thanks!\n\n{WALK}\n\nEat well.", "Thanks!\n\nEat well."),
    (f"Thanks! To log it, {ASKED.lower()}? For example, \"20 minutes\".", f"Thanks! To log it, {ASKED.lower()}?"),
    (f'To log it, {ASKED.lower()} (for example, "20 minutes")?', f"To log it, {ASKED.lower()}?"),
])
def test_any_copy_of_the_minutes_question_passes(message, left):
    d, violations = judged(message)
    assert (d["message_markdown"], d["question"], violations) == (left, WALK, [])


@pytest.mark.parametrize("message", [
    "Your walk was 20 minutes.", "Walk for 20 minutes tomorrow.", f"{WALK} Walk for 20 minutes tomorrow.", f"Your walk was 20 minutes. {WALK}",
    f"Thanks! {ASKED}? For example, 45 minutes.", f"Thanks! {ASKED}? For example, 20 minutes tomorrow.",
    f"Thanks! {ASKED}? 20 minutes is a good start.", "Did you enjoy it? For example, 20 minutes.",
    'How many minutes was your swim? For example, "20 minutes".',
])
def test_a_made_up_number_beside_the_question_is_still_rejected(message):
    assert any(v.startswith("UNGROUNDED") for v in judged(message)[1])


@pytest.mark.parametrize("pending", [None, Q])
def test_the_minutes_question_when_it_is_not_the_one_waiting_is_rejected(pending):
    assert any(v.startswith("UNGROUNDED") for v in judged(f"Thanks! {WALK}", pending)[1])


def test_a_claim_quoting_the_example_goes_with_it():
    claims = [{"text": "“20 minutes”", "ref": "f_1"}]
    assert judged(f"Thanks! {WALK}", claims=claims)[0]["claims"] == []


@pytest.mark.parametrize("q", [*WELLNESS_QUESTIONS.values(), WHERE_QUESTION, UNREAD_QUESTION, UNCLEAR_PAIN_QUESTION, plain_score_question("knee"),
                               'When you say "pump", do you mean your arms?'])
def test_the_other_questions(q):
    curly = q.replace("'", "’").replace(' "', " “").replace('"', "”")
    for said in (q, curly):
        assert compose.with_server_question(draft(f"Rest today. {said}"), q)["message_markdown"] == "Rest today."
        assert compose.with_server_question(draft(said), q) == draft("One quick question.", q)


def test_a_claim_that_only_quoted_the_question_goes_with_it():
    claims = [{"text": "1 to 5", "ref": "f_1"}, {"text": "7 h", "ref": "f_2"}, {"text": "9 kg", "ref": "f_3"}]
    out = compose.with_server_question(draft(f"You slept 7 h. {Q}", None, claims), Q)
    assert out["claims"] == claims[1:]                          # "9 kg" was never in the question: S8 still judges it
    kept = draft("Rate it 1 to 5 later.", None, claims[:1])
    assert compose.with_server_question(kept, Q)["claims"] == claims[:1]


def composer(message="", question=None):
    def _compose(messages, schema):
        out = grounded_composer(messages, schema)
        return {**out, "message_markdown": out["message_markdown"] + message, "question": question}
    return _compose


@pytest.fixture
def tell(db, redis, settings):
    async def _tell(uid, reasoning):
        ex = extraction(["recovery_check"], [fact("recovery_logs", {"local_date": "2026-12-21", "sleep_quality": "badly",
                                                                    "energy": 4}, "Slept badly, energy 4")])
        p = ScriptedProvider(fast=[ex], reasoning=reasoning)
        out = await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                                  uid, "Slept badly, energy 4 today", "k-1")
        async with db.engine.acquire() as c, c.transaction():
            await c.execute("SELECT set_config('app.user_id', $1, true)", str(uid))
            row = await c.fetchrow("SELECT fallback_used, validator_result FROM coaching_events WHERE user_id = $1", uid)
        checked = row["validator_result"]
        checked = json.loads(checked) if isinstance(checked, str) else checked
        return out, row["fallback_used"], checked, p
    return _tell


def drafts(p):
    return sum(t.value == "reasoning" for t, _ in p.calls)


@needs_db
@pytest.mark.parametrize("message, question", [("", None), ("", "How did you sleep?"), ("", "What is your goal?"), (f" {Q}", None)])
async def test_one_draft_is_enough(db, tell, message, question):
    out, fallback, checked, p = await tell(await make_user(db, "Asia/Kolkata"), composer(message, question))
    assert out["question"] == Q and Q not in out["message_markdown"]
    assert not fallback and checked["attempt_violations"] == [[]] and drafts(p) == 1


@needs_db
async def test_a_reply_that_is_only_the_minutes_question_needs_no_second_draft(db, redis, settings):
    ex = extraction(["log_cardio"], [fact("cardio_sessions", {"local_date": "2026-12-21", "modality": "walk"}, "went for a walk")])
    only = lambda messages, schema: {**grounded_composer(messages, schema), "message_markdown": WALK, "claims": []}  # noqa: E731
    p = ScriptedProvider(fast=[ex], reasoning=only)
    out = await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings),
                              await make_user(db, "Asia/Kolkata"), "went for a walk", "k-1")
    assert (out["message_markdown"], out["question"], drafts(p)) == ("One quick question.", WALK, 1) and not out.get("template")


@needs_db
async def test_a_draft_with_a_real_problem_is_still_rejected(db, tell):
    out, fallback, checked, p = await tell(await make_user(db, "Asia/Kolkata"), composer(" It is based on f_1."))
    assert fallback and out["question"] == Q and drafts(p) == 2
    assert checked["attempt_violations"] == [["LABEL_IN_TEXT: 'f_1'"]] * 2


@needs_db
async def test_the_fixed_reply_still_asks(db, tell):
    out, fallback, _, _ = await tell(await make_user(db, "Asia/Kolkata"), [ProviderError("down")])
    assert fallback and out["question"] == Q
