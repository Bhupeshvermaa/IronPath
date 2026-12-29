"""Old chat messages, read on a later day (domain/chat_history.py). A row here for every change of the word lists."""
import dataclasses

import httpx
import pytest

from app.config import DEFAULT_SUPPORT_RESOURCES_TEXT as SUPPORT_RESOURCES_TEXT
from app.domain.chat_history import HIDDEN_TEXT, shown_message, shown_reply
from app.llm.dev_provider import dev_provider
from app.main import app
from app.pipeline import compose
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user


def said(text, *, supportive=False, part="all", **more):
    return shown_reply({"message_markdown": text, "receipts": [], **more}, supportive=supportive, part=part)


FIGURES = ["Stay near 1,750 kcal today.", "About 120 g of protein is a good target.", "Stay on 1,750 for now.", "Your TDEE is about 2100."]
FINE = ["Squats today: 3 sets of 8 at 60 kg.", "You slept 5 h, so go lighter.", "You did 8,000 steps.", "Add 200 g of rice.",
        "Have a 30 minute walk.", "The hold was set on 25 Dec 2026.", "Your knee pain was 4/10 yesterday.", "Call 112.", "Rest for 180 seconds."]
WEIGHT = ["You weigh 82 kg now.", "Your weight is down 2 kg.", "Your body weight was 82.4 this morning.", "You lost 1.5 kg.", "You're at 82 kg."]


@pytest.mark.parametrize("text", FIGURES + WEIGHT + ["A small calorie deficit fits your goal.", "Try eating less at dinner.", "You've lost some weight."])
def test_supportive_mode_hides_the_whole_reply(text):
    got = said(f"Good work. {text} Do that every day.", supportive=True, question="Did you hit it?")
    assert (got["message_markdown"], got["question"], got["hidden"]) == (HIDDEN_TEXT, None, True)
    assert said(text) == {"message_markdown": text, "receipts": [], "hidden": False}            # and back when it ends


@pytest.mark.parametrize("text", FINE)
def test_ordinary_replies_stay(text):
    for supportive, part in ((True, "all"), (True, "none"), (False, "none"), (False, "calories_only")):
        assert said(text, supportive=supportive, part=part)["message_markdown"] == text


@pytest.mark.parametrize("text", FIGURES)
def test_paused_targets_hide_every_figure_to_eat(text):
    assert said(text, part="none")["hidden"]


def test_paused_targets_leave_body_weight():
    assert not any(said(t, part="none")["hidden"] for t in WEIGHT + ["You're losing about 0.5 kg a week.", "Your weight is falling 0.4% a week."])


@pytest.mark.parametrize("text,hidden", [("About 120 g of protein is a good target.", True), ("Stay near 1,750 kcal today.", False),
                                         ("Stay on 1,750 for now.", False), ("Aim for 1,750 kcal and 120 g protein.", True)])
def test_calories_only_hides_macros(text, hidden):
    assert said(text, part="calories_only")["hidden"] is hidden


def test_a_figure_in_the_question_hides_the_reply():
    assert said("Good.", supportive=True, question="Did you eat 1,750 kcal?")["hidden"]
    assert said("Good.", part="none", question="Did you eat 1,750 kcal?")["hidden"]


@pytest.mark.parametrize("text", ["ate 2000 kcal today", "had 1200 today", "a 500 kcal shake", "60g protein in lunch", "I weigh 82 kg", "I'm 82 kg now", "weight 82.4 today",
                                  "mera vajan 82 kg hai", "wazan 82", "lost 2 kg", "down to 80 kg", "मेरा वजन 82 किलो है"])
def test_the_users_own_words_in_supportive_mode_only(text):
    assert shown_message(text, supportive=True) is None
    assert shown_message(text, supportive=False) == text


@pytest.mark.parametrize("text", ["ate 2 rotis and dal", "bench 60 kg for 8 reps", "slept 5 hours", "walked 30 min", "I want to eat less", "knee pain 6/10", "200 g rice", "ran 5 km"])
def test_the_users_other_words_stay(text):
    assert shown_message(text, supportive=True) == text                                         # diet wording of their own too


def test_a_stored_weight_hides_its_message_whatever_the_words():
    assert shown_message("82.4 this morning", supportive=True, weighed=True) is None
    assert shown_message("82.4 this morning", supportive=False, weighed=True) == "82.4 this morning"


def test_what_was_saved_is_judged_alone():
    saved = [{"id": "w", "summary": "82.4 this morning"}, {"id": "m", "summary": "ate 2000 kcal"}, {"id": "s", "summary": "slept 5 h"}]
    got = shown_reply({"message_markdown": "Thank you for telling me.", "receipts": saved}, supportive=True, part="all", weights={"w"})
    assert (got["message_markdown"], [r["id"] for r in got["receipts"]], got["hidden"]) == ("Thank you for telling me.", ["s"], False)
    assert len(shown_reply({"message_markdown": "Hi.", "receipts": saved}, supportive=False, part="none", weights={"w"})["receipts"]) == 3


def test_fixed_safety_and_support_texts_are_never_hidden():
    red = compose.escalation_reply(("S1_CHEST_PAIN",), "112")["message_markdown"]
    texts = [red, compose.escalation_reply(("X",), "112")["message_markdown"], compose.HOLD_TEXT, compose.LIFT_TEXT, compose.CLEARANCE_CARD_TEXT,
             compose.SIGNAL_TEXT, compose.SUPPORTIVE_TEXT, *compose.EXIT_TEXT.values(), compose.extraction_unavailable_reply()["message_markdown"]]
    for t in texts:
        assert said(t, supportive=True)["message_markdown"] == t, t
        assert said(t, part="none")["message_markdown"] == t, t
    got = said("You can eat 1200 kcal. Call 112 now.", supportive=True, safety_level="red", support={"text": SUPPORT_RESOURCES_TEXT})
    assert not got["hidden"] and got["support"]["text"] == SUPPORT_RESOURCES_TEXT
    assert said(FIGURES[0], supportive=True, support={"text": SUPPORT_RESOURCES_TEXT})["support"]        # stays beside hidden words


async def test_history_and_a_reply_sent_again_follow_todays_mode(db, redis, settings, owner, monkeypatch):
    d = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis), settings=dataclasses.replace(settings, dev_auth=True))
    app.state.deps = d
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}
    first = await run_chat_turn(d, uid, "ate 2000 kcal today", "old-key-1")
    await run_chat_turn(d, uid, "slept 5 hours", "old-key-2")
    words = "Stay near 1,750 kcal today."
    await owner.execute("UPDATE coaching_messages SET content = $2, structured = structured || jsonb_build_object('message_markdown', $2::text, "
                        "'recommendations', '[{\"payload\": {\"kcal\": 1750}}]'::jsonb, 'next_action', '{\"label\": \"Eat 1750\"}'::jsonb) "
                        "WHERE user_id = $1 AND structured->>'event_id' = $3", uid, words, first["event_id"])
    weighed = await owner.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content, idempotency_key) "
                                   "SELECT conversation_id, user_id, 'user', '82.4 this morning', 'old-key-3' FROM coaching_messages WHERE user_id = $1 LIMIT 1 RETURNING id", uid)
    await owner.execute("INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, capture_method, source_message_id, source_span, series) "
                        "VALUES ($1, 'body_weight', 82.4, 'kg', now(), current_date, 'chat_extraction', $2, '82.4 this morning', 'unspecified')", uid, weighed)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async def read():
            r = await client.get("/api/v1/coach/history", headers=h)
            assert r.status_code == 200
            return r

        async def again():
            return await run_chat_turn(d, uid, "ate 2000 kcal today", "old-key-1")

        def check_open(r, reply):
            m = r.json()["messages"]
            assert [x["text"] for x in m][:3] == ["ate 2000 kcal today", words, "slept 5 hours"] and m[4]["text"] == "82.4 this morning"
            assert not any(x["hidden"] for x in m)
            assert (reply["message_markdown"], reply["recommendations"][0]["payload"]) == (words, {"kcal": 1750})
        check_open(await read(), await again())

        await owner.execute("UPDATE users SET nutrition_mode = 'supportive' WHERE id = $1", uid)
        r, reply = await read(), await again()
        m = r.json()["messages"]
        assert [x["hidden"] for x in m] == [True, True, False, False, True]
        assert [x["text"] for x in m][:3] == [None, None, "slept 5 hours"]
        assert not any(x in r.text for x in ("kcal", "1,750", "1750", "2000", "82.4"))              # nowhere in the answer
        assert (reply["message_markdown"], reply["recommendations"], reply["next_action"]) == (HIDDEN_TEXT, [], None)
        assert reply["event_id"] == first["event_id"] and "1750" not in str(reply)

        await owner.execute("UPDATE users SET nutrition_mode = 'standard' WHERE id = $1", uid)
        check_open(await read(), await again())                                                     # nothing was changed in what is stored

        for part, hidden in (("none", True), ("calories_only", False)):                             # the plan screen's rule
            async def target(conn, user, part=part):
                return None, part
            monkeypatch.setattr("app.pipeline.chat_read.started_target", target)
            m, reply = (await read()).json()["messages"], await again()
            assert [x["hidden"] for x in m] == [False, hidden, False, False, False]
            assert (reply["message_markdown"] == HIDDEN_TEXT, reply["recommendations"]) == (hidden, [])
