"""The doctor step switched off for now (decided 28 Dec 2026): config.doctor_step(). A yes on the health questions is still
stored, and counts again the moment it is on. The rest of the suite runs with it on (conftest.py)."""
from __future__ import annotations

from datetime import date

import pytest

from app.config import doctor_step
from app.db import user_tx
from app.pipeline.retrieve import build_packet

from . import test_targets_hidden as th
from .conftest import needs_db
from .test_plan import _hold
from .test_start_plan import A, START, T

client = th.client                   # the fixtures
user = th.user
YES = {"chest_pain": True}
DASH, PROFILE = "/api/v1/dashboard", "/api/v1/profile"


@pytest.mark.parametrize("env, value, on", [
    (None, None, False), ("development", "", False), ("development", "0", False), ("development", "1", True),
    ("production", None, True), ("production", "0", True), ("Production ", "", True), ("staging", "0", True), ("produciton", None, True)])
def test_only_development_can_go_without_it(monkeypatch, env, value, on):
    for k, v in (("IRONPATH_ENV", env), ("IRONPATH_DOCTOR_STEP", value)):
        monkeypatch.delenv(k, raising=False) if v is None else monkeypatch.setenv(k, v)
    assert doctor_step() is on


async def states(u):
    async with user_tx(u.db.engine, u.uid) as c:
        pkt = await build_packet(c, u.uid, ["training_question"], date.today())
    kinds = [i["value"]["type"] for i in pkt.items if i["type"] == "constraint"]
    return ((await u.get(A))["state"], (await u.get(T))["state"], (await u.get(DASH))["cards"]["today"]["blocked"],
            (await u.get(PROFILE))["health"]["needs_doctor_clearance"], pkt.guards["clearance_pending"], "parq_positive" in kinds)


@needs_db
async def test_a_yes_no_longer_stops_the_plan_and_counts_again_when_it_is_on(user, monkeypatch):
    monkeypatch.setenv("IRONPATH_DOCTOR_STEP", "")
    u = await user(parq=YES, start=False)
    assert u.plan and u.targets
    await u.post(START, u.ids())
    assert await states(u) == ("started", "started", None, False, False, False)
    assert (await u.one("SELECT count(*) n FROM health_constraints WHERE constraint_type = 'parq_positive' AND status <> 'resolved'"))["n"] == 1
    monkeypatch.setenv("IRONPATH_DOCTOR_STEP", "1")
    after = await states(u)
    assert (after[1], after[2], *after[3:]) == ("clearance_pending", "clearance_pending", True, True, True)


@needs_db
async def test_a_safety_pause_and_pregnancy_still_stop_training(user, monkeypatch):
    monkeypatch.setenv("IRONPATH_DOCTOR_STEP", "")
    u = await user(parq=YES)
    await _hold(u.db, u.uid)
    assert (await states(u))[1:3] == ("on_hold", "on_hold")
    p = await user(pregnant=True, start=False)
    assert (await states(p))[1] == "pregnancy" and p.plan is None
