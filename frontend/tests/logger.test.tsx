import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import TodayPage from "../app/page";
import WorkoutPage from "../app/workout/page";
import { localAt } from "../lib/day";
import { countUnsent, read, stopSync } from "../lib/queue";
import { saveSession } from "../lib/session";
import type { Workout } from "../lib/types";
import { fakeApi } from "./fakeApi";
import { board, fresh, lift, logged, next, opened, planned, router, server, session, SESSION, workout } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => router, useSearchParams: () => new URLSearchParams() }));
fresh();
let bad: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  saveSession(SESSION);
  bad = vi.spyOn(console, "error");
});
afterEach(() => {
  expect(bad).not.toHaveBeenCalled(); // no React warning
  cleanup();
  stopSync();
  vi.useRealTimers();
});

const DAY = localAt(new Date(), "Asia/Kolkata").day;
const PLAN = [planned("Goblet squat"), planned("Press", { implement_count: 2 }), planned("Leg curl", { load_mode: "stack", implement_count: null }),
  planned("Plank", { load_type: "timed", load_mode: null, implement_count: null, next: next({ text: "2 sets of 20 seconds", words: [], effort: null }), last_time: null })];
const ready = (over: Partial<Workout> = {}) => workout({ local_date: DAY, planned: { plan_session_id: "ps", name: "Full body B", est_minutes: 38, exercises: PLAN }, ...over });
const isOpen = (over: Partial<Workout> = {}, ...e: Parameters<typeof session>) =>
  ready({ state: "in_progress", open_session: session(...(e.length ? e : [opened("Goblet squat", 1), opened("Press", 0, { exercise: lift("Press", { implement_count: 2 }) })])), ...over });

const text = () => document.body.textContent ?? "";
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const tap = (name: string | RegExp) => fireEvent.click(button(name));
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
async function show(today: Workout) {
  const s = fakeApi(today);
  if (today.open_session) s.keys.set(today.open_session.id, "");
  render(<WorkoutPage />);
  await screen.findByRole("region", { name: "Today's session" });
  return s;
}
const seen = () => fireEvent(document, new Event("visibilitychange"));
const synced = () => waitFor(() => expect(countUnsent().n).toBe(0));
async function log(name: string, weight: string | null, count: string) {
  tap(`Log a set of ${name}`);
  if (weight !== null) type(/^Weight/, weight);
  type(/^(Reps|Seconds)( on each side)?$/, count);
  tap("Save set");
}
const block = (name: string) => screen.getByRole("heading", { level: 3, name }).closest("li")!;

test("start, log, edit, delete, finish: the whole way, and the summary", async () => {
  const s = await show(ready());
  tap("Start workout");
  await screen.findByText("Workout in progress");
  await synced();
  await log("Goblet squat", "20", "10");
  await within(block("Goblet squat")).findByText("Set 1: 20 kg, 10 reps");
  await within(block("Goblet squat")).findByText("Synced");
  expect((screen.getByLabelText("Weight (kg)") as HTMLInputElement).value).toBe(""); // empty again
  tap("Close");
  tap("Edit set 1 of Goblet squat");
  type("Reps", "9");
  tap("Save change");
  await within(block("Goblet squat")).findByText("Set 1: 20 kg, 9 reps");
  await log("Press", "12.5", "8");
  expect(text()).toContain("25 kg in total, 12.5 kg in each hand, 8 reps");
  await synced();
  tap("Delete set 1 of Press");
  tap("Yes, delete");
  await waitFor(() => expect(block("Press").textContent).toContain("No sets logged"));
  await synced();
  s.summary = { id: "x", status: "completed", exercises: [], review: { value: { sets: 1, volume_kg: 180, cardio_minutes: 0, words: [], exercises: [
    { name: "Goblet squat", sets_done: 1, sets_planned: 3, slab_sets: 0, next: next() }] } } };
  tap("Finish workout");
  tap("Yes, finish");
  const done = await screen.findByRole("region", { name: "Workout summary" });
  expect(done.textContent).toBe("Workout summary1 set180 kg lifted in total (weight times reps)Goblet squat: 1 of 3 setsNext time: 17.5 kg, 3 sets of 8 to 12 reps");
  expect(text()).toContain("Workout done for today");
  const sent = s.changes();
  expect(sent.map((c) => c.method)).toEqual(["POST", "PUT", "PUT", "PUT", "DELETE", "POST"]);
  expect(sent[2].body).toMatchObject({ replaces_set_id: sent[1].path.split("/").at(-1), set_index: 1, reps: 9 });
  expect(sent[3].body).toMatchObject({ load: 25, load_unit: "kg" });
  expect(new Set(sent.flatMap((c) => c.body?.idempotency_key ?? [])).size).toBe(4);
  await waitFor(() => expect(read("u1").ops).toEqual([]));
});

test("the form is empty: the coach's target is above it, never in it", async () => {
  await show(isOpen({}, opened("Goblet squat", 0), opened("Leg curl", 0, { exercise: lift("Leg curl", { load_mode: "stack", implement_count: null }), next: next({ text: "slab 6, 2 sets of 10 to 15 reps" }) })));
  tap("Log a set of Goblet squat");
  expect(block("Goblet squat").textContent).toContain("17.5 kg, 3 sets of 8 to 12 reps");
  expect(screen.getAllByRole("textbox").map((i) => (i as HTMLInputElement).value)).toEqual(["", ""]);
  expect((screen.getByLabelText(/Reps left/) as HTMLSelectElement).value).toBe("");
  tap("Log a set of Leg curl");
  expect(screen.getAllByRole("radio").map((r) => (r as HTMLInputElement).checked)).toEqual([false, false, false]);
  tap("Save set");
  expect(screen.getByRole("alert").textContent).toBe("Choose how the weight is marked.");
  fireEvent.click(screen.getByLabelText("Numbered slabs"));
  type(/^Slab number$/, "x");
  expect(countUnsent().n).toBe(0);
});

test("without signal: start, log, refresh, and it is all sent in order once", async () => {
  const s = await show(ready());
  s.offline = true;
  tap("Start workout");
  await screen.findByText(/This workout isn't sent yet/);
  await log("Goblet squat", "20", "10");
  await log("Plank", null, "30");
  expect(screen.getAllByText("Saved on device")).toHaveLength(2);
  expect(await screen.findByText("3 workout changes are saved on this device, not sent yet.")).toBeTruthy();
  seen();
  await screen.findByText(/No signal: not checked since .*You can go on logging/);
  expect(block("Goblet squat").textContent).toContain("17.5 kg, 3 sets"); // the same day: targets stay
  cleanup(); // the page is closed, and opened again with signal
  stopSync();
  s.offline = false;
  render(<WorkoutPage />);
  await waitFor(() => expect(screen.getAllByText("Synced")).toHaveLength(2));
  expect(s.changes().map((c) => c.method)).toEqual(["POST", "PUT", "PUT"]);
  expect(screen.queryByText(/not sent yet/)).toBeNull();
});

test("back online by itself", async () => {
  const s = await show(isOpen());
  s.offline = true;
  await log("Goblet squat", "20", "10");
  await screen.findByRole("button", { name: "Try now" });
  s.offline = false;
  fireEvent(window, new Event("online"));
  await synced();
  await waitFor(() => expect(screen.queryByRole("button", { name: "Try now" })).toBeNull());
});

test("an answer it can't read takes the old page away, unlike no answer", async () => {
  const s = await show(isOpen());
  s.today = { ...s.today, blocked: undefined as never };
  seen();
  await screen.findByText(/can't read the answer/);
  expect(text()).not.toContain("17.5 kg");
});

test("on another day without signal: no targets and nothing of yesterday's plan to start", async () => {
  const s = await show(isOpen());
  s.offline = true;
  vi.useFakeTimers({ now: Date.now() + 86_400_000, toFake: ["Date"] });
  seen();
  await screen.findByText(/No signal/);
  expect(text()).not.toContain("17.5 kg, 3 sets");
  expect(text()).toContain("Set 1: 16 kg, 12 reps");
  cleanup();
  vi.useRealTimers();
  const t = await show(ready());
  t.offline = true;
  vi.useFakeTimers({ now: Date.now() + 86_400_000, toFake: ["Date"] });
  seen();
  await screen.findByText(/No signal/);
  expect(screen.queryByRole("button", { name: "Start workout" })).toBeNull();
  expect(text()).not.toContain("Full body B");
});

test("a page open past midnight starts nothing", async () => {
  const s = await show(ready());
  vi.useFakeTimers({ now: Date.now() + 86_400_000, toFake: ["Date"] });
  tap("Start workout");
  await screen.findByText(/The day has changed/);
  expect(s.changes()).toEqual([]);
  expect(read("u1").ops).toEqual([]);
});

describe("finishing", () => {
  test("waits for the sets, says so, and goes last", async () => {
    const s = await show(isOpen());
    s.offline = true;
    await log("Goblet squat", "20", "10");
    tap("Finish workout");
    tap("Yes, finish");
    await screen.findByText("Finishing: 1 change still to send first.");
    expect(screen.queryByRole("button", { name: /^(Log a set|Edit|Delete|Finish|Stop)/ })).toBeNull();
    s.offline = false;
    tap("Try now");
    await screen.findByText("Workout done for today");
    expect(s.changes().map((c) => c.path.split("/").at(-1))).toEqual([expect.stringMatching(/-/), "finish"]);
  });
  test("with no sets: stop without finishing instead", async () => {
    const s = await show(isOpen({}, opened("Goblet squat", 0)));
    tap("Finish workout");
    expect(screen.queryByRole("button", { name: "Yes, finish" })).toBeNull();
    tap("Stop without finishing");
    expect(text()).toContain("This workout won't count as a finished one.");
    tap("Yes, stop");
    await screen.findByRole("button", { name: "Start workout" });
    expect(s.changes().map((c) => c.path)).toEqual(["/workouts/s1/abandon"]);
  });
  test("cardio alone is enough", async () => {
    await show(isOpen({ open_session: { ...session(opened("Goblet squat", 0)), cardio: [{}] } }));
    tap("Finish workout");
    expect(button("Yes, finish")).toBeTruthy();
  });
  test("over 12 hours after the start: asks when, and never guesses", async () => {
    const started = new Date(Date.now() - 20 * 3_600_000);
    const s = await show(isOpen({ open_session: { ...session(opened("Goblet squat", 1)), started_at: started.toISOString() } }));
    tap("Finish workout");
    tap("Yes, finish");
    expect(screen.getByRole("alert").textContent).toBe("Add the day and time you finished.");
    const at = (h: number) => { const l = localAt(new Date(started.getTime() + h * 3_600_000), "Asia/Kolkata"); return `${l.day}T${l.time}`; };
    for (const h of [-1, 13]) {
      type("When did you finish?", at(h));
      tap("Yes, finish");
      expect(screen.getByRole("alert").textContent).toContain("at most 12 hours later");
    }
    expect(s.changes()).toEqual([]);
    type("When did you finish?", at(1));
    tap("Yes, finish");
    await synced();
    expect(Math.abs(Date.parse(s.changes()[0].body.finished_at) - started.getTime() - 3_600_000)).toBeLessThan(60_000);
  });
  test("stopping one from long ago sends no time, which the server would refuse", async () => {
    const s = await show(isOpen({ open_session: { ...session(opened("Goblet squat", 1)), started_at: "2026-12-01T04:00:00Z" } }));
    tap("Stop without finishing");
    tap("Yes, stop");
    await synced();
    expect(s.changes()[0].body).toEqual({});
  });
});

describe("while training is blocked", () => {
  test("an open workout: no targets, no new sets; what is there can be changed, finished or stopped", async () => {
    const s = await show(isOpen({ blocked: "on_hold" }));
    expect(text()).toContain("Training is paused");
    expect(text()).not.toContain("17.5 kg");
    expect(screen.queryByRole("button", { name: /^Log a set/ })).toBeNull();
    tap("Edit set 1 of Goblet squat");
    type("Reps", "9");
    tap("Save change");
    await synced();
    expect(s.changes()).toHaveLength(1);
    expect(button("Finish workout")).toBeTruthy();
  });
  test.each([["on_hold", "training is paused"], ["clearance_pending", "waiting for a doctor's OK"], ["pregnancy", "no training plan right now"]])(
    "%s found out when the start is sent: why, no targets, and the sets stay until the user decides", async (code, said) => {
      const s = await show(ready());
      s.offline = true;
      tap("Start workout");
      await log("Goblet squat", "20", "10");
      s.offline = false;
      s.refuse = (c) => (c.path === "/workouts" ? [409, code] : null);
      s.today = ready({ state: code, blocked: code, planned: null });
      fireEvent.click(await screen.findByRole("button", { name: "Try now" }));
      const box = await screen.findByRole("region", { name: "Needs attention" });
      expect(box.textContent).toContain(`This workout couldn't be started: ${said}.`);
      expect(box.textContent).toContain("Goblet squat: 20 kg, 10 reps");
      await waitFor(() => expect(text()).not.toContain("17.5 kg"));
      expect(screen.queryByRole("button", { name: /^(Log a set|Edit|Delete|Finish)/ })).toBeNull();
      tap("Remove");
      tap("Keep it");
      expect(countUnsent().n).toBe(2);
      tap("Remove");
      tap("Yes, remove");
      await waitFor(() => expect(screen.queryByRole("region", { name: "Needs attention" })).toBeNull());
      expect(countUnsent().n).toBe(0);
    });
});

test("a rest day has nothing to start", async () => {
  await show(ready({ state: "rest_day", planned: null }));
  expect(screen.queryByRole("button", { name: "Start workout" })).toBeNull();
});

test("an exercise the pain rules out: no form for it", async () => {
  await show(isOpen({}, opened("Goblet squat", 1, { next: next({ decision: "swap", words: ["Swap it."], effort: null }) }), opened("Row", 0)));
  expect(block("Goblet squat").textContent).toContain("leave this one out today");
  expect(within(block("Goblet squat")).queryByRole("button", { name: /^Log a set/ })).toBeNull();
  expect(within(block("Row")).getByRole("button", { name: /^Log a set/ })).toBeTruthy();
});

test("editing a set keeps the pain told with it; deleting says it goes too", async () => {
  const e = opened("Goblet squat", 0);
  const s = await show(isOpen({}, { ...e, sets: [logged("a", { pain: { score: 5, region: "left lower back", quality: "sharp" } })] }));
  expect(text()).toContain("Set 1: 16 kg, 12 reps, left lower back pain 5 out of 10");
  tap("Edit set 1 of Goblet squat");
  type("Reps", "9");
  tap("Save change");
  expect(text()).toContain("9 reps, left lower back pain 5 out of 10");
  await synced();
  expect(s.changes()[0].body.pain).toEqual({ score: 5, region: "lower_back", side: "left", quality: "sharp" });
  await waitFor(() => expect(button("Delete set 1 of Goblet squat")).toBeTruthy());
  tap("Delete set 1 of Goblet squat");
  expect(text()).toContain("The pain you told with it is deleted too.");
});

test("a kind of exercise it doesn't know: update needed, no form", async () => {
  await show(isOpen({}, opened("Chain press", 0, { exercise: lift("Chain press", { load_mode: "chain" }) })));
  expect(block("Chain press").textContent).toContain("Update needed");
  expect(screen.queryByRole("button", { name: /^Log a set/ })).toBeNull();
});

test("another workout is open: it is shown, and this one waits until it is closed", async () => {
  const s = await show(ready());
  s.today = isOpen({}, opened("Row", 1));
  s.keys.set("s1", "");
  tap("Start workout");
  const box = await screen.findByRole("region", { name: "Needs attention" });
  expect(box.textContent).toContain("while another one is open");
  await screen.findByRole("heading", { level: 3, name: "Row" });
  tap("Stop without finishing");
  tap("Yes, stop");
  await waitFor(() => expect(s.changes().map((c) => c.path)).toEqual(["/workouts", "/workouts/s1/abandon", "/workouts"]));
  await screen.findByRole("heading", { level: 3, name: "Goblet squat" });
});

test("closed somewhere else: said, with the sets that were not added", async () => {
  const s = await show(isOpen());
  s.today = ready({ state: "done", today_sessions: [{ id: "s1", status: "completed" }] });
  s.summary = { id: "s1", status: "completed", review: null, exercises: [{ id: "e", exercise: { name: "Goblet squat" }, sets: [logged("a")] }] };
  await log("Press", "10", "8");
  const box = await screen.findByRole("region", { name: "Needs attention" });
  expect(box.textContent).toContain("already closed somewhere else");
  expect(box.textContent).toContain("Press: 20 kg in total, 10 kg in each hand, 8 reps");
  expect((await screen.findByRole("region", { name: "Workout summary" })).textContent).toBe("Workout summaryGoblet squat: 1 set");
  tap("Remove");
  tap("Yes, remove");
  await waitFor(() => expect(read("u1").ops).toEqual([]));
});

test("a set number already taken: sent again as an extra set, under a new id", async () => {
  const s = await show(isOpen());
  const e = s.today.open_session!.exercises[0];
  s.today = { ...s.today, open_session: session({ ...e, sets: [...e.sets, logged("theirs", { set_index: 2 })] }) };
  await log("Goblet squat", "20", "10");
  await screen.findByText("Set 2: 16 kg, 12 reps");
  const box = await screen.findByRole("region", { name: "Needs attention" });
  tap("Check and send again");
  expect((within(box).getByLabelText("Reps") as HTMLInputElement).value).toBe("10");
  tap("Send again");
  await synced();
  const [a, b] = s.changes();
  expect(b.path).not.toBe(a.path);
  expect([a.body.set_index, b.body.set_index]).toEqual([2, 3]);
  await waitFor(() => expect(screen.getAllByText(/^Set \d/)).toHaveLength(3));
});

test("a finish the server refuses can be taken back", async () => {
  const s = await show(isOpen());
  s.refuse = (c) => (c.path.endsWith("finish") ? [422, "bad_time"] : null);
  tap("Finish workout");
  tap("Yes, finish");
  await screen.findByText(/the time looks wrong/);
  tap("Go back to the workout");
  expect(button("Finish workout")).toBeTruthy();
  expect(read("u1").ops).toEqual([]);
});

test("a device that can't store a set keeps it in the form", async () => {
  await show(isOpen());
  const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("full"); });
  await log("Goblet squat", "20", "10");
  spy.mockRestore();
  expect(text()).toContain("nothing was logged");
  expect((screen.getByLabelText("Weight (kg)") as HTMLInputElement).value).toBe("20");
});

describe("signing out with changes waiting", () => {
  test("asks first, and keeps them", async () => {
    const s = await show(isOpen());
    s.offline = true;
    await log("Goblet squat", "20", "10");
    tap("Sign out");
    expect(text()).toContain("1 workout change is not sent yet. It stays on this device");
    tap("Stay signed in");
    expect(router.replace).not.toHaveBeenCalled();
    tap("Sign out");
    tap("Sign out anyway");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(read("u1").ops).toHaveLength(1);
  });
  test("an ended sign-in keeps them too", async () => {
    const s = await show(isOpen());
    s.signedOut = true;
    await log("Goblet squat", "20", "10");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(read("u1").ops).toHaveLength(1);
  });
});

test("another page sends what is waiting", async () => {
  const s = await show(isOpen());
  s.offline = true;
  await log("Goblet squat", "20", "10");
  cleanup();
  stopSync();
  const put = vi.fn(() => ({}));
  server({ "GET /dashboard": board(), "PUT /workouts/s1/sets/": put });
  render(<TodayPage />);
  await waitFor(() => expect(put).toHaveBeenCalledOnce());
});

test("with nothing waiting, another page asks for nothing more", async () => {
  const spy = server({ "GET /dashboard": board() });
  render(<TodayPage />);
  await screen.findByRole("region", { name: "Today's session" });
  expect(spy).toHaveBeenCalledOnce();
});

test("the summary: targets hidden by the server stay hidden, slabs are not in the total, a finish here after midnight counts", async () => {
  localStorage.setItem("ironpath.queue.u1", JSON.stringify({ session: null, ops: [], finished: { id: "late", at: new Date().toISOString() } }));
  const s = fakeApi(ready({ state: "rest_day", planned: null }));
  s.summary = { id: "late", status: "completed", exercises: [], review: { value: { sets: 4, volume_kg: 1240.5, cardio_minutes: 20, words: ["There are no targets for next time right now."], exercises: [
    { name: "Leg curl", sets_done: 2, sets_planned: 2, slab_sets: 2, next: null }, { name: "Row", sets_done: 2, sets_planned: null, slab_sets: 0, next: next({ decision: "swap", words: ["Swap it."] }) }] } } };
  render(<WorkoutPage />);
  const box = await screen.findByRole("region", { name: "Workout summary" });
  expect(box.textContent).toBe("Workout summary4 sets, 20 minutes of cardio1,240.5 kg lifted in total (weight times reps), without the sets marked in slabs"
    + "There are no targets for next time right now.Leg curl: 2 of 2 setsRow: 2 setsSwap it.");
  expect(s.calls.map((c) => c.path)).toContain("/workouts/late");
});
