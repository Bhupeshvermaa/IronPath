// Slice 4e-1: today's workout, kept on this device for when there is no signal.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import TodayPage from "../app/page";
import CardioPage from "../app/workout/cardio/page";
import WorkoutPage from "../app/workout/page";
import { copyMeal, dashboard, saveMeal } from "../lib/api";
import { copyUser, heardOfPause, saveCopy } from "../lib/copy";
import { countUnsent, messages, read, stopSync } from "../lib/queue";
import { clearSession, readSession, saveSession } from "../lib/session";
import type { Workout } from "../lib/types";
import { readDay, savedDay } from "../lib/workoutDay";
import { fakeApi } from "./fakeApi";
import { board, fresh, opened, router, server, session, SESSION, today, walked, workout } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => router, useSearchParams: () => new URLSearchParams() }));
fresh();
const KEY = "ironpath.workout";
const DAY = "2026-12-24";
let bad: ReturnType<typeof vi.spyOn>;
const at = (iso: string) => vi.setSystemTime(new Date(iso));
const later = (ms = 1000) => vi.setSystemTime(Date.now() + ms);
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-24T02:10:00Z") }); // 7:40 am in India
  saveSession(SESSION);
  bad = vi.spyOn(console, "error");
});
afterEach(() => {
  expect(bad).not.toHaveBeenCalled();
  cleanup();
  stopSync();
  vi.useRealTimers();
});

const ready = (over: Partial<Workout> = {}) => workout({ local_date: DAY, ...over });
const isOpen = () => ready({ state: "in_progress", open_session: { ...session(opened("Goblet squat", 1)), cardio: [] } });
const paused = () => ready({ state: "on_hold", blocked: "on_hold", planned: null });
const text = () => document.body.textContent ?? "";
const tap = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const kept = () => savedDay()?.data ?? null;
const start = () => screen.queryByRole("button", { name: "Start workout" });
/** Another page of the app, opened now. */
function open(page = <WorkoutPage />) {
  cleanup();
  stopSync();
  later();
  render(page);
}
/** Read with signal, then the signal goes. */
async function gone(w: Workout = ready()) {
  const s = fakeApi(w);
  await readDay("tok-1");
  s.offline = true;
  return s;
}

describe("opening it without signal", () => {
  test("the same day: today's plan with its targets, and when that was checked; it can be started, logged and sent later", async () => {
    const s = await gone();
    at("2026-12-24T12:30:00Z");
    render(<WorkoutPage />);
    await screen.findByText(/^No signal: not checked since 7:40 am\./);
    expect(text()).toContain("17.5 kg, 3 sets of 8 to 12 reps");
    tap("Start workout");
    await screen.findByText(/This workout isn't sent yet/);
    open(); // and again: the start is kept with the changes, the plan in the copy
    await screen.findByText(/This workout isn't sent yet/);
    expect(text()).toContain("17.5 kg, 3 sets of 8 to 12 reps");
    s.offline = false;
    fireEvent(window, new Event("online"));
    await waitFor(() => expect(countUnsent().n).toBe(0));
    await waitFor(() => expect(text()).not.toContain("No signal"));
    expect(s.changes().map((c) => c.method)).toEqual(["POST"]);
    await waitFor(() => expect(kept()?.today.open_session).toBeTruthy());
  });
  test("the next day: nothing of that plan, nothing to start, and the day it was checked", async () => {
    await gone();
    at("2026-12-25T02:10:00Z");
    render(<WorkoutPage />);
    await screen.findByText(/not checked since Thursday, 24 December, 7:40 am\./);
    expect(text()).not.toMatch(/Full body B|17\.5 kg/);
    expect(start()).toBeNull();
    expect(screen.getByRole("link", { name: "Log cardio" })).toBeTruthy();
    expect(document.querySelector("header")!.textContent).not.toContain("24 December"); // never yesterday as the page's day
  });
  test("the next day with a workout open: it goes on, without targets", async () => {
    await gone(isOpen());
    at("2026-12-25T02:10:00Z");
    render(<WorkoutPage />);
    await screen.findByText(/You can go on logging/);
    expect(text()).toContain("Set 1: 16 kg, 12 reps");
    expect(text()).not.toContain("17.5 kg");
  });
  test("the cardio page has the same copy", async () => {
    const s = fakeApi(ready());
    s.alone = [walked("a", { workout_session_id: null, capture_method: "form" })];
    await readDay("tok-1");
    s.offline = true;
    render(<CardioPage />);
    await screen.findByText("Walk: 20 minutes");
    expect(text()).toContain("No signal: not checked since 7:40 am.");
  });
  test("a day-old copy names no day on the cardio page's header", async () => {
    await gone();
    at("2026-12-25T02:10:00Z");
    render(<CardioPage />);
    await screen.findByText(/not checked since Thursday/);
    expect(document.querySelector("header")!.textContent).not.toContain("24 December");
  });
  test("a page already open stays when there is no copy", async () => {
    const s = fakeApi(ready());
    render(<WorkoutPage />);
    await screen.findByRole("button", { name: "Start workout" });
    localStorage.removeItem(KEY);
    s.offline = true;
    fireEvent(window, new Event("online"));
    await screen.findByText(/^No signal/);
    expect(start()).toBeTruthy();
  });
  test("with signal the page's day is the server's, whatever this device's clock says", async () => {
    fakeApi(ready());
    at("2026-12-26T02:10:00Z");
    render(<WorkoutPage />);
    await screen.findByRole("region", { name: "Today's session" });
    expect(document.querySelector("header")!.textContent).toContain("24 December");
  });
  test("nothing saved: said, and nothing made up", async () => {
    fakeApi(ready()).offline = true;
    render(<WorkoutPage />);
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't reach Iron Path");
    expect(start()).toBeNull();
  });
  test("with signal the server's answer is shown, never the copy", async () => {
    const s = await gone();
    s.offline = false;
    s.today = paused();
    open();
    await screen.findByText("Training is paused");
    expect(text()).not.toMatch(/No signal|Full body B/);
  });
  test("Today shows no old figures without signal", async () => {
    await gone();
    render(<TodayPage />);
    await screen.findByRole("alert");
    expect(text()).not.toMatch(/Full body B|kcal/);
  });
});

describe("a slow answer, and a page that is kept", () => {
  afterEach(() => vi.unstubAllGlobals());
  /** The server answers only when told to. */
  function slow(w: Workout) {
    let go = () => {};
    const wait = new Promise<void>((r) => (go = r));
    server({ "GET /me": async () => { await wait; return { user_id: "u1", timezone: "Asia/Kolkata" }; }, "GET /workouts/today": w });
    return () => go();
  }
  const after = async (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
  beforeEach(() => {
    vi.useFakeTimers({ now: new Date("2026-12-24T02:10:00Z") });
  });
  test("after 4 seconds the copy, said to be unchecked; then the answer takes its place", async () => {
    await gone();
    const go = slow(paused());
    render(<WorkoutPage />);
    await after(3900);
    expect(text()).toContain("Loading");
    await after(200);
    expect(text()).toContain("No answer yet: not checked since 7:40 am.");
    expect(text()).toContain("17.5 kg, 3 sets of 8 to 12 reps");
    go();
    await after(10);
    expect(text()).toContain("Training is paused");
    expect(text()).not.toMatch(/No answer yet|17\.5 kg/);
  });
  test("still no answer in the end: no signal, and the copy stays", async () => {
    await gone();
    vi.stubGlobal("fetch", vi.fn(() => new Promise((_, fail) => setTimeout(() => fail(new Error("timeout")), 15_000))));
    render(<WorkoutPage />);
    await after(4100);
    expect(text()).toContain("No answer yet");
    await after(11_000);
    expect(text()).toContain("No signal: not checked since 7:40 am.");
    expect(text()).not.toContain("No answer yet");
    expect(start()).toBeTruthy();
  });
  test("a quick answer: the copy never shows, also later", async () => {
    await gone();
    const go = slow(paused());
    render(<WorkoutPage />);
    go();
    await after(5000);
    expect(text()).toContain("Training is paused");
    expect(text()).not.toContain("No answer yet");
  });
  test("no copy: it goes on loading", async () => {
    slow(ready());
    render(<WorkoutPage />);
    await after(5000);
    expect(text()).toContain("Loading");
  });
  test("a page already showing the server's answer isn't called unchecked while it is asked again", async () => {
    fakeApi(ready());
    render(<WorkoutPage />);
    await after(10);
    slow(ready());
    fireEvent(document, new Event("visibilitychange"));
    await after(5000);
    expect(text()).not.toContain("No answer yet");
    expect(start()).toBeTruthy();
  });
  test.each([[true, false], [false, true]])("pages kept: %s; a reload needs a signal: %s", async (kept, said) => {
    await gone();
    vi.stubGlobal("caches", { match: async () => (kept ? new Response("ok") : undefined) });
    Object.defineProperty(navigator, "serviceWorker", { value: { controller: {} }, configurable: true });
    render(<WorkoutPage />);
    await after(10);
    Reflect.deleteProperty(navigator, "serviceWorker");
    expect(text()).toContain("No signal");
    expect(text().includes("Reloading this page needs a signal")).toBe(said);
  });
  test("Today without signal links to the workout only when one is saved, and never beside figures", async () => {
    const link = () => screen.queryByRole("link", { name: "Open workout" });
    const s = fakeApi(ready());
    s.offline = true;
    render(<TodayPage />);
    await after(10);
    expect(link()).toBeNull();
    cleanup();
    await gone();
    render(<TodayPage />);
    await after(10);
    expect(link()!.getAttribute("href")).toBe("/workout");
    cleanup();
    server({ "GET /dashboard": board(), "GET /workouts/today": ready() });
    render(<TodayPage />);
    await after(10);
    expect(link()).toBeNull();
  });
});

describe("a pause always wins", () => {
  const without = async () => {
    open();
    await screen.findByText(/couldn't reach|Training is paused/);
    expect(start()).toBeNull();
    expect(text()).not.toContain("17.5 kg");
  };
  test("learned on Today, also when saving the workout again gets no answer", async () => {
    const s = await gone();
    later();
    server({ "GET /dashboard": board({ today: today({ state: "on_hold", blocked: "on_hold", planned: null }) }), "GET /workouts/today": "down" });
    render(<TodayPage />);
    await screen.findByText("Training is paused");
    await waitFor(() => expect(kept()).toBeNull());
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    expect(s.offline).toBe(true);
    await without();
  });
  test.each([["the server's", { blocked: "on_hold" as const }, false], ["none", {}, true]])("a workout open, pause: %s; logging on is offered only without one", async (_name, over, offered) => {
    await gone({ ...isOpen(), ...over });
    render(<WorkoutPage />);
    await screen.findByText(/^No signal/);
    expect(text().includes("You can go on logging")).toBe(offered);
  });
  test("learned on the cardio page: the workout page says so too", async () => {
    const s = await gone();
    s.offline = false;
    s.today = paused();
    open(<CardioPage />);
    await screen.findByText("Training is paused");
    s.offline = true;
    await without();
    expect(text()).toContain("Training is paused");
  });
  test.each([["a meal's note", (t: string) => saveMeal(t, { id: "m", body: {} } as never)], ["a copied meal's name", (t: string) => copyMeal(t, {} as never).catch(() => {})]])("told by %s", async (_name, send) => {
    await gone();
    later();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ note_effect: { level: "red", text: "x" } }), { status: 200 })));
    await send("tok-1");
    expect(savedDay()).toBeNull();
  });
  test.each([["support", { note_effect: { level: "support", text: "x" } }], ["none", { note_effect: { level: "none" }, notice: null }], ["no note", {}]])("%s is no pause", async (_name, answer) => {
    await gone();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(answer), { status: 200 })));
    await saveMeal("tok-1", { id: "m", body: {} } as never);
    expect(kept()).not.toBeNull();
  });
  test.each([["the workout's note", { level: "red" }], ["cardio logged in a pause", { notice: "Paused." }]])("told by %s", async (_name, answer) => {
    await gone();
    later();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(answer), { status: 200 })));
    await saveMeal("tok-1", { id: "m", body: {} } as never);
    expect(kept()).toBeNull();
  });
  test.each(["on_hold", "clearance_pending", "pregnancy", "no_safe_exercises"])("a change refused with %s", async (code) => {
    await gone();
    later();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: { code } }), { status: 409 })));
    await saveMeal("tok-1", { id: "m", body: {} } as never).catch(() => {});
    expect(kept()).toBeNull();
  });
  test("another refusal takes nothing away", async () => {
    await gone();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: { code: "id_conflict" } }), { status: 409 })));
    await saveMeal("tok-1", { id: "m", body: {} } as never).catch(() => {});
    expect(kept()).not.toBeNull();
  });
  test("a copy that knows of the pause stays; one that only knows of no safe exercises does not", async () => {
    const red = () => vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ note_effect: { level: "red" } }), { status: 200 })));
    await gone(paused());
    red();
    await saveMeal("tok-1", { id: "m", body: {} } as never);
    expect(kept()?.today.blocked).toBe("on_hold");
    later();
    await gone(ready({ state: "no_safe_exercises", blocked: "no_safe_exercises", planned: null }));
    red();
    await saveMeal("tok-1", { id: "m", body: {} } as never);
    expect(kept()).toBeNull();
  });
  test("a copy that already says no safe exercises stays when a change is refused for that", async () => {
    await gone(ready({ state: "no_safe_exercises", blocked: "no_safe_exercises", planned: null }));
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: { code: "no_safe_exercises" } }), { status: 409 })));
    await saveMeal("tok-1", { id: "m", body: {} } as never).catch(() => {});
    expect(kept()).not.toBeNull();
  });
  test("a pause heard of while the workout was loading: that answer is not saved", async () => {
    let answer: (() => void) | null = null;
    server({ "GET /workouts/today": () => new Promise((r) => (answer = () => r(ready()))), "PUT /nutrition": { note_effect: { level: "red" } } });
    const loading = readDay("tok-1");
    await waitFor(() => expect(answer).not.toBeNull());
    later();
    await saveMeal("tok-1", { id: "m", body: {} } as never);
    later();
    answer!();
    await loading;
    expect(kept()).toBeNull();
  });
  test("an answer asked for before the pause was heard of never comes back as a copy", async () => {
    const s = await gone();
    s.offline = false;
    const page = kept()!;
    const asked = Date.now();
    later();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ note_effect: { level: "red" } }), { status: 200 })));
    await saveMeal("tok-1", { id: "m", body: {} } as never);
    saveCopy("tok-1", asked, "u1", page);
    expect(kept()).toBeNull();
    later();
    saveCopy("tok-1", Date.now(), "u1", page); // a newer one does
    expect(kept()).not.toBeNull();
  });
  test("a red pain sent from Today still stops the workout page without signal", async () => {
    const s = await gone(isOpen());
    render(<WorkoutPage />);
    await screen.findByText(/You can go on logging/);
    tap("Log a set of Goblet squat");
    type(/^Weight/, "20");
    type("Reps", "10");
    tap("Something hurt?");
    fireEvent.click(screen.getByRole("radio", { name: "9" }));
    type("Where does it hurt?", "neck");
    tap("Save set");
    s.offline = false;
    open(<CardioPage />); // it is sent from here, and this page saves what the server then says
    await waitFor(() => expect(countUnsent().n).toBe(0));
    await waitFor(() => expect(kept()?.today.blocked).toBe("on_hold"));
    s.offline = true;
    open();
    await screen.findByText(/^No signal/);
    expect(text()).toContain("Stop this workout now, says the server.");
    expect(screen.queryByRole("button", { name: /^Log a set/ })).toBeNull();
  });
  test("a warning-sign message is still said without signal, and to nobody else", async () => {
    await gone();
    const m = { id: "n", sid: "s1", level: "red", text: "See a doctor.", support: null, number: "112" };
    localStorage.setItem("ironpath.queue.u1", JSON.stringify({ session: null, ops: [], finished: null, said: [m], once: null }));
    saveCopy("tok-1", Date.now(), "u1", kept()!);
    expect(messages().user).toBe("u1");
    clearSession();
    saveSession({ ...SESSION, token: "never seen" });
    expect(messages()).toEqual({ user: "", said: [] });
  });
});

test("whose messages may be shown is known from the copy, also once a pause has emptied it", () => {
  const token = "not asked about yet";
  saveSession({ ...SESSION, token });
  expect(messages().user).toBe("");
  saveCopy(token, Date.now(), "u7", { today: { blocked: null } });
  expect(messages().user).toBe("u7");
  heardOfPause();
  expect(messages().user).toBe("u7");
});

describe("nothing gets lost", () => {
  test("what was logged and sent is in the copy before it leaves the device", async () => {
    const s = fakeApi(isOpen());
    render(<WorkoutPage />);
    await screen.findByText(/^Set 1/);
    const forgotten: boolean[] = [];
    const set = Storage.prototype.setItem;
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, k: string, v: string) {
      if (k === "ironpath.queue.u1" && read("u1").ops.some((o) => o.state === "sent") && !v.includes('"sent"')) forgotten.push(localStorage.getItem(KEY)!.includes('"reps":11'));
      set.call(this, k, v);
    });
    const take = Storage.prototype.removeItem;
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(function (this: Storage, k: string) {
      if (k === "ironpath.queue.u1") forgotten.push(localStorage.getItem(KEY)!.includes('"reps":11'));
      take.call(this, k);
    });
    later();
    tap("Log a set of Goblet squat");
    type(/^Weight/, "20");
    type("Reps", "11");
    tap("Save set");
    await waitFor(() => expect(read("u1").ops).toEqual([]));
    expect(forgotten).toEqual([true]);
    s.offline = true;
    open();
    await screen.findByText(/^No signal/);
    expect(text()).toContain("20 kg, 11 reps");
  });
  test("a set sent from another page, not in the copy yet, is shown once", async () => {
    const s = await gone(isOpen());
    render(<WorkoutPage />);
    await screen.findByText(/You can go on logging/);
    tap("Log a set of Goblet squat");
    type(/^Weight/, "20");
    type("Reps", "11");
    tap("Save set");
    s.offline = false;
    open(<CardioPage />);
    await waitFor(() => expect(countUnsent().n).toBe(0));
    s.offline = true;
    open();
    await screen.findByText(/^No signal/);
    expect(text().match(/20 kg, 11 reps/g)).toHaveLength(1);
  });
  test("a device that is full: the page works, and the old copy is gone rather than wrong", async () => {
    const s = await gone();
    s.offline = false;
    s.today = isOpen();
    later();
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("full"); });
    expect((await readDay("tok-1")).today.state).toBe("in_progress");
    set.mockRestore();
    expect(localStorage.getItem(KEY)).toBeNull();
  });
  test("a slower, older answer never replaces a newer one", async () => {
    await gone();
    const page = kept()!;
    const old = Date.now() - 5000;
    saveCopy("tok-1", old, "u1", { ...page, today: { ...page.today, notes: ["old"] } } as never);
    expect(kept()?.today.notes).toEqual([]);
  });
  test("a copy from a clock that was ahead doesn't stay for good", async () => {
    at("2027-03-01T00:00:00Z");
    await gone();
    at("2026-12-24T03:00:00Z");
    const s = await gone(isOpen());
    expect(s.calls.length).toBeGreaterThan(0);
    expect(kept()?.today.state).toBe("in_progress");
  });
  test.each([["not JSON", "{"], ["no page", "{}"], ["another shape", JSON.stringify({ user: "u1", at: 1, page: { today: { blocked: null } } })]])("a copy that can't be read (%s) is no copy", (_name, stored) => {
    localStorage.setItem(KEY, stored);
    expect(savedDay()).toBeNull();
  });
  test("one with a part missing is no copy", async () => {
    await gone();
    const c = JSON.parse(localStorage.getItem(KEY)!);
    for (const spoil of [(p: any) => delete p.today.blocked, (p: any) => delete p.today.pain_rules.stop_text, (p: any) => (p.entries = [{ id: "x" }]), (p: any) => delete p.sent, (p: any) => (p.user = "u2"), (p: any) => (p.summary = { status: "completed" }), (p: any) => delete p.tz]) {
      const bent = structuredClone(c);
      spoil(bent.page);
      localStorage.setItem(KEY, JSON.stringify(bent));
      expect(savedDay()).toBeNull();
    }
    localStorage.setItem(KEY, JSON.stringify(c));
    expect(savedDay()).not.toBeNull();
  });
  test("an answer it can't read takes the copy away", async () => {
    const s = await gone();
    s.offline = false;
    later();
    s.today = { ...ready(), blocked: undefined as never };
    await readDay("tok-1").catch(() => {});
    expect(savedDay()).toBeNull();
  });
});

describe("it belongs to the sign-in", () => {
  test("signing out, signing in and an ended sign-in take it away; what waits to be sent stays", async () => {
    await gone();
    localStorage.setItem("ironpath.queue.u1", "{}");
    clearSession();
    expect(localStorage.getItem(KEY)).toBeNull();
    saveSession(SESSION);
    await gone();
    saveSession({ ...SESSION, token: "tok-2" });
    expect(localStorage.getItem(KEY)).toBeNull();
    saveSession(SESSION);
    await gone();
    at("2999-01-02T00:00:00Z");
    expect(readSession()).toBeNull();
    expect(localStorage.getItem(KEY)).toBeNull();
    expect(localStorage.getItem("ironpath.queue.u1")).toBe("{}");
  });
  test("once the sign-in has run out it is no copy", async () => {
    await gone();
    at("2999-01-02T00:00:00Z");
    expect(savedDay()).toBeNull();
  });
  test("a late 401 of an old sign-in leaves the new one's copy", async () => {
    await gone();
    clearSession("an older one");
    expect(kept()).not.toBeNull();
  });
  test("signed out while it was loading: nothing is saved", async () => {
    fakeApi(ready());
    const loading = readDay("tok-1");
    clearSession();
    await loading;
    expect(localStorage.getItem(KEY)).toBeNull();
    fakeApi(ready());
    saveSession(SESSION);
    const again = readDay("tok-1");
    clearSession();
    saveSession({ ...SESSION, token: "tok-2" });
    await again;
    expect(copyUser()).toBe("");
  });
  test("the server ends the sign-in: to sign in again, with no copy left", async () => {
    const s = await gone();
    s.offline = false;
    s.signedOut = true;
    render(<WorkoutPage />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(localStorage.getItem(KEY)).toBeNull();
  });
  test("it holds no token", async () => {
    await gone();
    expect(localStorage.getItem(KEY)).not.toContain("tok-1");
  });
  test("reading the dashboard alone saves nothing", async () => {
    server({ "GET /dashboard": board() });
    await dashboard("tok-1");
    expect(localStorage.getItem(KEY)).toBeNull();
  });
});
