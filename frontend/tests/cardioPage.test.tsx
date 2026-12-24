import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import CardioPage from "../app/workout/cardio/page";
import WorkoutPage from "../app/workout/page";
import { localAt, longDay, shiftDay } from "../lib/day";
import { ALONE, countUnsent, read, stopSync } from "../lib/queue";
import { clearSession, saveSession } from "../lib/session";
import type { LoggedCardio, Workout } from "../lib/types";
import { fakeApi } from "./fakeApi";
import { fresh, opened, router, session, SESSION, walked, workout } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => router, useSearchParams: () => new URLSearchParams() }));
fresh();
let bad: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-24T13:00:00Z") }); // 18:30 in India: "20 minutes ago" is today
  saveSession(SESSION);
  bad = vi.spyOn(console, "error");
});
afterEach(() => {
  expect(bad).not.toHaveBeenCalled(); // no React warning
  cleanup();
  stopSync();
  vi.useRealTimers();
});

const TZ = "Asia/Kolkata";
const DAY = "2026-12-24";
const day = (over: Partial<Workout> = {}) => workout({ local_date: DAY, state: "rest_day", planned: null, ...over });
const alone = (id: string, over: Partial<LoggedCardio> = {}) => walked(id, { workout_session_id: null, capture_method: "form", ...over });
const text = () => document.body.textContent ?? "";
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const tap = (name: string | RegExp) => fireEvent.click(button(name));
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const pick = (label: string) => fireEvent.click(screen.getByRole("radio", { name: label }));
const synced = () => waitFor(() => expect(countUnsent().n).toBe(0));
const clean = () => waitFor(() => expect(read("u1").ops).toEqual([]));
const box = (name: string) => screen.findByRole("region", { name });
const link = (name: string) => screen.getByRole("link", { name }).getAttribute("href");
const online = () => fireEvent(window, new Event("online"));
async function show(today = day(), ...entries: LoggedCardio[]) {
  const s = fakeApi(today);
  s.alone = entries;
  render(<CardioPage />);
  await box("Cardio");
  return s;
}
function reload(page = <CardioPage />) {
  cleanup();
  stopSync();
  render(page);
}
function cardio(minutes = "20", note = "") {
  tap(/^Add cardio/);
  pick("Walk");
  type("Minutes", minutes);
  if (note) type("Note (optional)", note);
}
function hurts(score: string, region: string) {
  tap("Something hurt?");
  pick(score);
  type("Where does it hurt?", region);
}

describe("cardio outside a workout", () => {
  test.each([["a rest day", day()], ["no plan", day({ state: "not_started" })], ["a workout ready", workout({ local_date: DAY })], ["a day that is done", day({ state: "done" })],
    ["no safe exercises", day({ state: "no_safe_exercises", blocked: "no_safe_exercises" })]])("%s: logged, edited and deleted, with no word of a pause", async (_name, today) => {
    const s = await show(today);
    expect(text()).toContain("No cardio in the last 7 days.");
    expect(text()).not.toMatch(/paused|No safe exercises/);
    expect(screen.queryByRole("button", { name: /Start workout/ })).toBeNull();
    tap("Add cardio");
    pick("Walk");
    type("Minutes", "20");
    tap("Save cardio");
    await screen.findByText("Walk: 20 minutes");
    await clean();
    const { idempotency_key, ...body } = s.changes()[0].body;
    expect(idempotency_key).toMatch(/^web-/);
    expect(body).toEqual({ modality: "walk", started_at: "2026-12-24T12:40:00.000Z", duration_min: 20 });
    expect(text()).toContain("Started 6:10 pm");
    tap(/^Edit Walk/);
    type("Minutes", "25");
    tap("Save change");
    await screen.findByText("Walk: 25 minutes");
    await clean();
    expect(s.alone.map((c) => c.duration_min)).toEqual([25]);
    expect(s.changes()[1].body.workout_session_id).toBeUndefined();
    tap(/^Delete Walk/);
    expect(document.querySelector("[role=group] button")?.textContent).toBe("Keep it");
    tap("Yes, delete");
    await clean();
    expect(s.alone).toEqual([]);
    expect(text()).not.toMatch(/calorie|kcal|999/i);
  });

  test("the last 7 days by day in the profile's timezone, newest first; chat's are marked and part of a workout is read only", async () => {
    const s = await show(day({ state: "in_progress", open_session: { ...session(opened("Goblet squat", 0)), cardio: [walked("w", { modality: "run", started_at: "2026-12-24T05:00:00Z" })] } }),
      alone("a", { started_at: "2026-12-24T04:00:00Z" }), alone("b", { modality: "swim", started_at: "2026-12-22T19:00:00Z", capture_method: "chat_extraction" }), alone("c", { modality: "cycle", started_at: "2026-12-20T04:00:00Z" }));
    const lists = screen.getAllByRole("list").map((l) => [l.getAttribute("aria-label"), within(l).getAllByRole("listitem").map((i) => i.textContent!.split(":")[0])]);
    expect(lists).toEqual([[`Cardio, Today, ${longDay(DAY)}`, ["Run", "Walk"]], [`Cardio, Yesterday, ${longDay("2026-12-23")}`, ["Swim"]], [`Cardio, ${longDay("2026-12-20")}`, ["Bike ride"]]]);
    const item = (name: RegExp) => screen.getByText(name).closest("li")!;
    expect(item(/^Run/).textContent).toContain("Part of a workout");
    expect(within(item(/^Run/)).queryAllByRole("button")).toEqual([]);
    expect(item(/^Swim/).textContent).toContain("Started 12:30 am. Told in chat");
    expect(item(/^Walk/).textContent).not.toMatch(/chat|workout/);
    tap(/^Edit Swim/);
    tap("Save change");
    await clean();
    expect(s.changes()[0].body).toMatchObject({ replaces_id: "b", started_at: "2026-12-22T19:00:00Z" });
    expect(s.alone).toHaveLength(3);
  });

  test("while a workout is open: said, kept apart from it, and not in its list", async () => {
    const s = await show(day({ state: "in_progress", open_session: { ...session(opened("Goblet squat", 0)), cardio: [] } }));
    s.keys.set("s1", "");
    expect(text()).toContain("Cardio logged here is kept apart from it.");
    expect(link("Back to the workout")).toBe("/workout");
    s.offline = true;
    cardio();
    tap("Save cardio");
    await screen.findByText("Walk: 20 minutes");
    expect(read("u1").ops[0].sid).toBe(ALONE);
    reload(<WorkoutPage />);
    s.offline = false;
    reload(<WorkoutPage />);
    await box("Today's session");
    await synced();
    expect(screen.queryByText(/^Walk/)).toBeNull();
    expect(link("Log cardio outside this workout")).toBe("/workout/cardio");
    expect(s.today.open_session!.cardio).toEqual([]);
    tap("Finish workout");
    expect(text()).toContain("nothing to finish"); // it doesn't count for the workout
    expect(read("u1").ops).toHaveLength(1); // the page that shows it takes it off
    reload();
    await screen.findByText("Walk: 20 minutes");
    await clean();
  });

  test.each([["ready", workout({ local_date: DAY })], ["rest", day()], ["blocked", day({ state: "on_hold", blocked: "on_hold" })], ["none", day({ state: "not_started" })], ["unknown", day({ state: "deload" })]])("the workout page links here: %s", async (_name, today) => {
    fakeApi(today);
    render(<WorkoutPage />);
    expect((await screen.findByRole("link", { name: "Log cardio" })).getAttribute("href")).toBe("/workout/cardio");
  });

  test("a day that isn't over 7 days ago can be told; an older one is stopped in the form, not in the queue", async () => {
    const s = await show();
    cardio();
    type("Started", `${shiftDay(DAY, -8)}T07:15`);
    tap("Save cardio");
    expect(screen.getByRole("alert").textContent).toContain("more than 7 days ago");
    expect(read("u1").ops).toEqual([]);
    type("Started", `${shiftDay(DAY, -6)}T07:15`);
    tap("Save cardio");
    await clean();
    expect(localAt(new Date(s.alone[0].started_at), TZ)).toEqual({ day: shiftDay(DAY, -6), time: "07:15" });
  });

  test("an answer it can't read shows nothing: an entry that doesn't say whether it is part of a workout", async () => {
    const s = fakeApi(day());
    s.alone = [walked("x", { capture_method: "form" })];
    render(<CardioPage />);
    await screen.findByText(/can't read the answer/);
  });
});

describe("while training is paused", () => {
  test.each([["on_hold", "Training is paused"], ["clearance_pending", "Waiting for a doctor's OK"], ["pregnancy", "No training plan right now"]])("%s: said, and cardio already done is still taken", async (blocked, words) => {
    await show(day({ state: blocked, blocked, notes: ["The server's reason."] }));
    expect(text()).toContain(words);
    expect(text()).toContain("The server's reason.");
    tap("Add cardio you already did");
    pick("Walk");
    type("Minutes", "20");
    tap("Save cardio");
    await screen.findByText("Walk: 20 minutes");
    await clean();
  });
  test("the server's notice is kept over a reload until it is read, and the pause stays on the page", async () => {
    await show(day({ state: "on_hold", blocked: "on_hold" }));
    cardio();
    tap("Save cardio");
    await screen.findByText("Training is paused, says the server.");
    await clean();
    reload();
    await screen.findByText("Training is paused, says the server.");
    tap("OK");
    await waitFor(() => expect(text()).not.toContain("says the server")); // on a busy machine the page may hear of it a moment later
    expect(read("u1").said).toEqual([]);
    expect(text()).toContain("Training is paused");
  });
  test("a block this version doesn't know is a pause too", async () => {
    await show(day({ state: "new_rule", blocked: "new_rule" }));
    expect(text()).toContain("Update needed");
    expect(button("Add cardio you already did")).toBeTruthy();
  });
});

describe("pain", () => {
  test("9/10 without signal: stops at once, on the workout page too and after a reload, until the server's hold does", async () => {
    const s = await show(workout({ local_date: DAY }));
    s.offline = true;
    cardio();
    hurts("9", "knee");
    tap("Save cardio");
    const stop = await screen.findByRole("alert", { name: "Stop" });
    expect(document.activeElement).toBe(stop);
    expect(screen.getAllByRole("alert", { name: "Stop" })).toHaveLength(1);
    expect(button("Add cardio you already did")).toBeTruthy();
    s.offline = false;
    let answer = () => {};
    s.hold = new Promise((r) => (answer = r)); // the answer takes its time
    reload(<WorkoutPage />);
    await box("Today's session");
    expect(screen.getByRole("alert", { name: "Stop" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Start workout" })).toBeNull();
    answer();
    await synced();
    await screen.findByText("Training is paused");
  });
  test("once sent, the hold keeps the stop on the page, for today's entry only", async () => {
    const s = await show();
    cardio();
    hurts("9", "knee");
    tap("Save cardio");
    await screen.findByText("Training is paused");
    await clean();
    expect(screen.getByRole("alert", { name: "Stop" })).toBeTruthy();
    tap(/^Edit Walk/);
    type("Minutes", "30");
    tap("Save change");
    expect(read("u1").ops.at(-1)!.stop).toBeUndefined(); // told before
    await clean();
    expect(s.changes()[1].body).toMatchObject({ pain: { score: 9, region: "knee" } });
    tap(/^Delete Walk/);
    expect(text()).toContain("A pause on your training stays until a doctor has checked you.");
    s.alone = [alone("old", { started_at: "2026-12-22T05:00:00Z", pain: { score: 9, region: "knee", quality: null } })];
    reload();
    await screen.findByText(/^Walk: 20 minutes, knee pain 9/);
    expect(screen.queryByRole("alert", { name: "Stop" })).toBeNull();
    expect(text()).toContain("Training is paused");
  });
  test("a smaller pain gives the server's relief words", async () => {
    await show();
    cardio();
    hurts("5", "knee");
    tap("Save cardio");
    await screen.findByText(/While it settles, says the server\./);
    expect(screen.queryByRole("alert", { name: "Stop" })).toBeNull();
  });
});

describe("notes", () => {
  test("a warning sign is kept until read; the same note with an edit says nothing again; a note can be taken off", async () => {
    const s = await show();
    cardio("20", "chest felt odd");
    tap("Save cardio");
    expect((await screen.findByRole("alert", { name: "Stop" })).textContent).toContain("Something in your note, says the server.");
    await clean();
    reload();
    await screen.findByRole("alert", { name: "Stop" });
    tap("OK");
    await screen.findByText("Walk: 20 minutes, with a note");
    expect(text()).not.toContain("chest felt odd");
    tap(/^Edit Walk/);
    type("Minutes", "21");
    tap("Save change");
    await screen.findByText(/^Walk: 21/);
    await clean();
    expect(screen.queryByRole("alert", { name: "Stop" })).toBeNull();
    tap(/^Edit Walk/);
    type("Note (optional)", "");
    tap("Save change");
    await screen.findByText("Walk: 21 minutes");
    await clean();
    expect(s.changes()[2].body).not.toHaveProperty("notes");
    expect(text()).toContain("Training is paused");
  });
  test("support is said for each entry, and doesn't use up a workout's one time", async () => {
    await show();
    for (const n of [1, 2]) {
      cardio("20", `throw up ${n}`);
      tap("Save cardio");
      const said = await screen.findByRole("status", { name: "Support" });
      fireEvent.click(within(said).getByRole("button", { name: "OK" }));
      await clean();
      expect(screen.queryByRole("status", { name: "Support" })).toBeNull();
    }
    expect(read("u1").once).toBeNull();
  });
});

describe("the queue", () => {
  test("refused: fixed here, with no link to go elsewhere; what comes after it waits", async () => {
    const s = await show();
    s.refuse = (c) => (c.method === "PUT" ? [422, "bad_time"] : null);
    cardio();
    tap("Save cardio");
    const need = await box("Needs attention");
    expect(need.textContent).toContain("its start time is too long ago");
    expect(screen.queryByRole("link", { name: "See what needs attention" })).toBeNull();
    cardio("40");
    tap("Save cardio");
    expect(s.changes()).toHaveLength(1);
    s.refuse = null;
    tap("Check and send again");
    tap("Send again");
    await clean();
    expect(s.changes().slice(1).map((c) => [c.body.duration_min, "workout_session_id" in c.body])).toEqual([[20, false], [40, false]]);
  });
  test("a lost answer is sent again the same, and stored once", async () => {
    const s = await show();
    s.loseNext = true;
    cardio();
    tap("Save cardio");
    await waitFor(() => expect(s.changes()).toHaveLength(1));
    online();
    await clean();
    expect(s.changes()[1]).toEqual(s.changes()[0]);
    expect(s.alone).toHaveLength(1);
  });
  test("signed out: it stays, is never shown to or sent for someone else, and goes when its owner is back", async () => {
    const s = await show();
    s.offline = true;
    cardio();
    tap("Save cardio");
    cleanup();
    stopSync();
    s.offline = false;
    s.signedOut = true;
    render(<CardioPage />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(read("u1").ops).toHaveLength(1);
    cleanup();
    s.signedOut = false;
    s.user = "u2";
    clearSession();
    saveSession({ ...SESSION, token: "theirs-too" });
    reload();
    await box("Cardio");
    expect(text()).toContain("No cardio in the last 7 days.");
    expect(s.alone).toEqual([]);
    cleanup();
    s.user = "u1";
    saveSession({ ...SESSION, token: "mine-again" });
    reload();
    await screen.findByText("Walk: 20 minutes");
    await clean();
    expect(s.alone).toHaveLength(1);
  });
  test("a device that can't store it says so and keeps the form", async () => {
    await show();
    cardio();
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("full"); });
    tap("Save cardio");
    set.mockRestore();
    expect(screen.getAllByRole("alert").map((a) => a.textContent).join()).toContain("couldn't save");
    expect(button("Save cardio")).toBeTruthy();
  });
  test("a delete this device can't store says so, and nothing changes", async () => {
    await show(day(), alone("a"));
    tap(/^Delete Walk/);
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("full"); });
    tap("Yes, delete");
    set.mockRestore();
    expect(screen.getByRole("alert").textContent).toContain("couldn't save that, so nothing changed");
    expect(text()).toContain("Walk: 20 minutes");
  });
  test("cardio waiting for a workout is not shown as cardio on its own", async () => {
    const s = await show(day({ state: "in_progress", open_session: { ...session(opened("Goblet squat", 0)), cardio: [] } }));
    s.offline = true;
    reload(<WorkoutPage />);
    s.offline = false;
    reload(<WorkoutPage />);
    await box("Today's session");
    s.offline = true;
    cardio();
    tap("Save cardio");
    s.offline = false;
    s.refuse = () => [503, "busy"]; // it stays waiting
    reload();
    await box("Cardio");
    expect(text()).toContain("No cardio in the last 7 days.");
  });
  test("a stop the server has long had doesn't hold the workout page once the pause is lifted", async () => {
    const op = { id: "x", sid: ALONE, state: "sent", code: "", stop: { text: "Stop.", number: "112" }, kind: "cardio", body: { idempotency_key: "k", modality: "walk", started_at: "2026-12-24T05:00:00Z", duration_min: 5 } };
    localStorage.setItem("ironpath.queue.u1", JSON.stringify({ session: null, ops: [op], finished: null, said: [], once: null }));
    fakeApi(workout({ local_date: DAY }));
    render(<WorkoutPage />);
    expect(await screen.findByRole("button", { name: "Start workout" })).toBeTruthy();
  });
  test("no signal: the open page stays, and names no day as today", async () => {
    const s = await show(day(), alone("a"));
    s.offline = true;
    online();
    await screen.findByText(/^No signal: not checked since/);
    expect(screen.getByRole("list").getAttribute("aria-label")).toBe(`Cardio, ${longDay(DAY)}`);
    expect(button("Add cardio")).toBeTruthy();
  });
});
