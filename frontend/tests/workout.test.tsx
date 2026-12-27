import { render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import TodayPage from "../app/page";
import WorkoutPage from "../app/workout/page";
import { saveSession } from "../lib/session";
import { api, board, fresh, next, opened, planned, router, server, session, SESSION, today, workout } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => router, useSearchParams: () => new URLSearchParams() }));
fresh();
const text = () => document.body.textContent ?? "";
async function show(answer: unknown) {
  saveSession(SESSION);
  const spy = server({ "GET /workouts/today": answer });
  render(<WorkoutPage />);
  await screen.findByRole("region").catch(() => null);
  return spy;
}
const names = () => screen.queryAllByRole("heading", { level: 3 }).map((h) => h.textContent);
const block = (name: string) => screen.getByRole("heading", { level: 3, name }).closest("li")!.textContent;
const LAST = "Last time, Monday 21 December: 16 kg for 12, 12 and 12 reps.";

test("ready: each exercise in order, in the server's words", async () => {
  const spy = await show(workout());
  expect(spy.mock.calls[1][0]).toBe("http://127.0.0.1:8000/api/v1/workouts/today");
  expect(text()).toContain("Full body B38 min, 2 exercises");
  expect(names()).toEqual(["Goblet squat", "Plank"]);
  expect(block("Goblet squat")).toBe("Goblet squatCoach 17.5 kg, 3 sets of 8 to 12 repsStop each set with about 2 reps left in you. Rest 90 seconds between sets."
    + `You reached the top of the range, so the weight goes up a step.${LAST}`);
  expect(block("Plank")).toBe("PlankCoach 2 sets of 20 secondsRest 60 seconds between sets.");
});

test("a slab number starts its line like a sentence", async () => {
  await show(workout({ planned: { plan_session_id: "ps", name: "A", est_minutes: 30, exercises: [planned("Leg curl", { next: next({ text: "slab 6, 2 sets of 10 to 15 reps" }) })] } }));
  expect(block("Leg curl")).toContain("Leg curlCoach Slab 6, 2 sets");
});

test("it can be started, and nothing can be logged before that", async () => {
  await show(workout());
  expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Sign out", "Start workout"]);
});

test("an exercise the pain rules out: swap it, and no target", async () => {
  const words = ["This exercise doesn't suit your pain right now: swap it."];
  await show(workout({ planned: { plan_session_id: "ps", name: "A", est_minutes: 30, exercises: [planned("Goblet squat", {
    next: next({ decision: "swap", text: "doesn't suit your pain right now, so swap it", words, effort: null }), last_time: null })] } }));
  expect(block("Goblet squat")).toBe(`Goblet squat${words[0]}`);
});

const open = session(opened("Goblet squat", 2), opened("Plank", 1), opened("Band row", 0, { target: null, next: null, last_time: null }));

test("an open session: its own exercises with the sets logged, not today's plan", async () => {
  await show(workout({ state: "in_progress", open_session: open }));
  expect(text()).toContain("Workout in progress");
  expect(text()).not.toContain("Full body B");
  expect(names()).toEqual(["Goblet squat", "Plank", "Band row"]);
  expect(block("Goblet squat")).toMatch(/^Goblet squatCoach 17.5 kg.*Set 1: 16 kg, 12 repsSynced.*Set 2: 16 kg/);
  expect(block("Plank")).toContain("Set 1: ");
  expect(block("Band row")).toBe("Band rowNo sets loggedLog a set"); // one the user added has no target
});

describe("while training is blocked", () => {
  test.each([["on_hold", "Training is paused"], ["clearance_pending", "Waiting for a doctor's OK"],
    ["pregnancy", "No training plan right now"], ["no_safe_exercises", "No safe exercises to suggest"]])("%s: why, and no exercise, even if one is sent", async (why, said) => {
    await show(workout({ state: why, blocked: why, notes: ["Please see a doctor."] }));
    expect(text()).toContain(said);
    expect(text()).toContain("Please see a doctor.");
    expect(names()).toEqual([]);
    expect(text()).not.toMatch(/Full body B| kg/);
  });
  test("an open session keeps its names and logged sets only, whatever came with it", async () => {
    await show(workout({ state: "in_progress", blocked: "on_hold", open_session: open }));
    expect(text()).toContain("Training is paused");
    expect(block("Goblet squat")).toBe("Goblet squatSet 1: 16 kg, 12 repsSyncedEditDeleteSet 2: 16 kg, 12 repsSyncedEditDelete");
  });
});

test.each([["done", "Workout done for today"], ["rest_day", "Rest day"], ["not_started", "No plan started yet"]])("%s: said, with no targets", async (state, said) => {
  await show(workout({ state, open_session: open }));
  expect(text()).toContain(said);
  expect(names()).toEqual([]);
  expect(text()).not.toContain(" kg");
});

test.each([workout({ state: "deload" }), workout({ blocked: "on_hold" }), workout({ state: "in_progress", blocked: "new_rule", open_session: open }), workout({ planned: null })])(
  "a day it doesn't know shows no exercise (%#)", async (w) => {
    await show(w);
    expect(text()).toContain("Update needed");
    expect(names()).toEqual([]);
  });

test.each([
  { ...workout(), blocked: undefined }, { ...workout(), notes: undefined }, { ...workout(), open_session: undefined },
  workout({ planned: { plan_session_id: "ps", name: "A", est_minutes: 1, exercises: [planned("Goblet squat", { next: { decision: "progress" } as never })] } }),
  workout({ planned: { plan_session_id: "ps", name: "A", est_minutes: 1, exercises: [planned("Goblet squat", { next: undefined as never })] } }),
])("an answer it can't read shows nothing of it (%#)", async (w) => {
  await show(w);
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(text()).toContain("can't read the answer");
  expect(names()).toEqual([]);
});

describe("the link on Today", () => {
  const link = () => screen.queryByRole("link", { name: "See the exercises" });
  async function onToday(t: Parameters<typeof today>[0]) {
    saveSession(SESSION);
    api([200, board({ today: today(t) })]);
    render(<TodayPage />);
    await screen.findByRole("region", { name: "Today's session" });
  }
  test.each([{}, { state: "in_progress" }, { state: "in_progress", blocked: "on_hold" }])("is there while there is a session to see (%#)", async (t) => {
    await onToday(t);
    expect(link()?.getAttribute("href")).toBe("/workout");
  });
  test.each([{ state: "done" }, { state: "rest_day", planned: null }, { state: "on_hold", blocked: "on_hold" }, { state: "deload" }])("is not there otherwise (%#)", async (t) => {
    await onToday(t);
    expect(link()).toBeNull();
  });
  test.each([{ state: "rest_day", planned: null }, { state: "not_started", planned: null }, { state: "on_hold", blocked: "on_hold", planned: null }])("cardio can be logged on any day, so the page is linked (%#)", async (t) => {
    await onToday(t);
    expect(screen.getByRole("link", { name: "Open workout" }).getAttribute("href")).toBe("/workout");
  });
  test("one link to the page at most", async () => {
    await onToday({ state: "done" });
    expect(screen.queryByRole("link", { name: "Open workout" })).toBeNull();
  });
});
