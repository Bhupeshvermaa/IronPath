import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import FoodPage from "../app/food/page";
import TodayPage from "../app/page";
import WorkoutPage from "../app/workout/page";
import { localAt, shiftDay } from "../lib/day";
import { countUnsent, read, stopSync } from "../lib/queue";
import { clearSession, saveSession } from "../lib/session";
import type { LoggedCardio, OpenSession, Workout } from "../lib/types";
import { fakeApi } from "./fakeApi";
import { board, counted, fresh, opened, router, server, session, SESSION, walked, workout } from "./helpers";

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
});

const DAY = localAt(new Date(), "Asia/Kolkata").day;
const EARLIER = shiftDay(DAY, -2);
const isOpen = (over: Partial<OpenSession> = {}, day: Partial<Workout> = {}) =>
  workout({ local_date: DAY, state: "in_progress", open_session: { ...session(opened("Goblet squat", 0)), ...over }, ...day });
const text = () => document.body.textContent ?? "";
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const tap = (name: string | RegExp) => fireEvent.click(button(name));
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const pick = (label: string) => fireEvent.click(screen.getByRole("radio", { name: label }));
const checked = () => screen.getAllByRole("radio").filter((r) => (r as HTMLInputElement).checked);
const synced = () => waitFor(() => expect(countUnsent().n).toBe(0));
const box = (name: string) => screen.findByRole("region", { name });
async function show(today: Workout) {
  const s = fakeApi(today);
  s.keys.set("s1", "");
  for (const c of today.open_session?.cardio ?? []) s.keys.set(c.id, "");
  render(<WorkoutPage />);
  await box("Today's session");
  return s;
}
function reload(page = <WorkoutPage />) {
  cleanup();
  stopSync();
  render(page);
}
const online = () => fireEvent(window, new Event("online"));
function note(words: string) {
  tap(/^(Add a note|Edit note)$/);
  type("Note about this workout", words);
  tap("Save note");
}
function cardio(minutes = "20", activity = "Walk") {
  tap(/^Add cardio/);
  pick(activity);
  type("Minutes", minutes);
}
function hurts(score: string, region: string) {
  tap("Something hurt?");
  pick(score);
  type("Where does it hurt?", region);
}

describe("cardio in the workout", () => {
  test("nothing is chosen but the start time, which follows the minutes until the user changes it", async () => {
    const s = await show(isOpen());
    tap("Add cardio");
    expect(checked()).toEqual([]);
    tap("Save cardio");
    expect(screen.getByRole("alert").textContent).toBe("Choose the activity.");
    pick("Walk");
    const started = () => (screen.getByLabelText("Started") as HTMLInputElement).value;
    expect(started()).toBe("");
    type("Minutes", "20");
    const offered = started();
    expect(offered).toMatch(/^\d{4}-\d\d-\d\dT\d\d:\d\d$/);
    type("Minutes", "50");
    expect(started() < offered).toBe(true);
    type("Started", `${EARLIER}T07:15`);
    type("Minutes", "30");
    expect(started()).toBe(`${EARLIER}T07:15`);
    pick("Easy");
    pick("Easy"); // tapped again: cleared
    expect(checked()).toHaveLength(1);
    expect(screen.queryByLabelText(/^Incline \(/)).toBeNull();
    tap("Distance or speed (optional)");
    type(/^Distance/, "2");
    tap("Save walk");
    await synced();
    expect(s.changes()[0].path).toMatch(/^\/workouts\/cardio\/[0-9a-f-]{36}$/);
    const { idempotency_key, ...rest } = s.changes()[0].body;
    expect(idempotency_key).toMatch(/^web-/);
    expect(rest).toEqual({ modality: "walk", started_at: `${EARLIER}T01:45:00.000Z`, duration_min: 30, distance_km: 2, workout_session_id: "s1" });
    expect(text()).toContain("Walk: 30 minutes, 2 km");
    expect(text()).not.toMatch(/calorie|kcal|\bsteps\b/i);
  });
  test("an edit is a new id that keeps pain and note, says nothing twice, and a delete takes it away", async () => {
    const s = await show(isOpen({ cardio: [walked("c1", { notes: "chest tight", pain: { score: 3, region: "left knee", quality: null } })] }));
    tap(/^Edit Walk/);
    expect((screen.getByLabelText("Note (optional)") as HTMLTextAreaElement).value).toBe("chest tight");
    type("Minutes", "25");
    tap("Save change");
    await synced();
    expect(s.changes()[0].body).toMatchObject({ replaces_id: "c1", duration_min: 25, notes: "chest tight", pain: { score: 3, region: "knee", side: "left" } });
    expect(s.changes()[0].path).toMatch(/cardio\/[0-9a-f-]{36}$/); // a new id, not "c1"
    expect(screen.queryByRole("alert", { name: "Stop" })).toBeNull(); // the server said it when the note was first sent
    await screen.findByText(/Walk: 25 minutes/);
    await waitFor(() => expect(read("u1").ops).toEqual([]));
    tap(/^Delete Walk/);
    expect(text()).toContain("The pain you told with it is deleted too.");
    tap("Yes, delete");
    await waitFor(() => expect(text()).not.toContain("Walk: 25"));
    await synced();
    expect(s.changes().at(-1)!.method).toBe("DELETE");
  });
  test("a red pain without signal stops the workout at once and after a reload; it is sent once", async () => {
    const s = await show(isOpen());
    s.offline = true;
    cardio();
    hurts("9", "knee");
    tap("Save walk");
    const stop = await screen.findByRole("alert", { name: "Stop" });
    expect(stop.textContent).toContain("Stop this workout now, says the server.");
    expect(document.activeElement).toBe(stop);
    expect(screen.queryByRole("button", { name: /^Log a set/ })).toBeNull();
    reload();
    await screen.findByRole("alert", { name: "Stop" });
    s.offline = false;
    reload();
    await screen.findByText("Training is paused");
    await waitFor(() => expect(read("u1").ops).toEqual([]));
    expect(screen.getByRole("alert", { name: "Stop" })).toBeTruthy(); // the hold, and the cardio says why
    expect(s.changes()).toHaveLength(1);
    expect(Object.keys(s.changes()[0].body)).not.toEqual(expect.arrayContaining(["stop"]));
  });
  test("a pain that takes exercises out says so", async () => {
    const s = await show(isOpen());
    s.offline = true;
    cardio();
    hurts("5", "knee");
    tap("Save walk");
    await screen.findByText(/While it settles, says the server\. Which exercises to leave out is checked once this is sent/);
  });
  test("while training is paused: cardio already done can be added, and the server says why nothing changes", async () => {
    await show(isOpen({}, { blocked: "on_hold" }));
    cardio();
    tap("Save walk");
    const said = await screen.findByText("Training is paused, says the server.");
    await synced();
    await screen.findByText("Walk: 20 minutes");
    reload();
    await screen.findByText("Training is paused, says the server.");
    tap("OK");
    expect(said.isConnected).toBe(false);
    expect(text()).not.toContain("says the server");
    expect(button("Add cardio you already did")).toBeTruthy();
  });
  test("refused: checked and sent again under a new id, with its place in line", async () => {
    const s = await show(isOpen());
    s.refuse = (c) => (c.path.includes("cardio") ? [422, "bad_time"] : null);
    cardio();
    tap("Save walk");
    const need = await box("Needs attention");
    expect(need.textContent).toContain("its start time is too long ago");
    expect(need.textContent).toContain("Walk: 20 minutes");
    s.refuse = null;
    tap("Check and send again");
    tap("Send again");
    await synced();
    const [a, b] = s.changes();
    expect(a.path).not.toBe(b.path);
    expect(a.body.idempotency_key).not.toBe(b.body.idempotency_key);
  });
  test("a refused edit sent again still takes the old entry's place", async () => {
    const s = await show(isOpen({ cardio: [walked("c1")] }));
    s.refuse = (c) => (c.path.includes("cardio") ? [422, "bad_time"] : null);
    tap(/^Edit Walk/);
    tap("Save change");
    await box("Needs attention");
    s.refuse = null;
    tap("Check and send again");
    tap("Send again");
    await synced();
    expect(s.changes().map((c) => c.body.replaces_id)).toEqual(["c1", "c1"]);
  });
  test("closed somewhere else: cardio and the note are named, and an unread note is warned about", async () => {
    const s = await show(isOpen());
    s.offline = true;
    cardio();
    tap("Save walk");
    note("felt odd");
    s.offline = false;
    s.today = { ...s.today, state: "done", open_session: null };
    online();
    const need = await box("Needs attention");
    await waitFor(() => expect(need.textContent).toContain("already closed somewhere else"));
    expect(need.textContent).toContain("Walk: 20 minutes");
    expect(need.textContent).toContain("Your note about this workout");
    tap("Remove");
    expect(need.textContent).toContain("Its note was never checked for warning signs.");
    tap("Yes, remove");
    expect(read("u1").ops).toEqual([]);
  });
  test("cardio whose shape it can't read takes the page away", async () => {
    fakeApi(isOpen({ cardio: [{ id: "c" } as LoggedCardio] }));
    render(<WorkoutPage />);
    await screen.findByText(/can't read the answer/);
  });
});

describe("the workout's note", () => {
  test("saved, and its words are only ever in its form", async () => {
    const s = await show(isOpen());
    tap("Add a note");
    expect(text()).toContain("they aren't saved as pain reports");
    expect(text()).toContain("Put how hard the workout was in its own field");
    tap("Save note");
    expect(screen.getByRole("alert").textContent).toBe("Write something first.");
    tap("Close");
    note("  ate 1200 kcal, good session ");
    await synced();
    expect(s.changes()[0]).toMatchObject({ method: "PUT", path: "/workouts/s1/notes", body: { text: "ate 1200 kcal, good session" } });
    await screen.findByText("Your note is saved.");
    await waitFor(() => expect(read("u1").ops).toEqual([]));
    expect(text()).not.toContain("1200");
    reload();
    await screen.findByText("Your note is saved.");
    expect(text()).not.toContain("1200");
    expect(text()).not.toContain("Notes are not read as facts."); // the form has said it
    note("ate 1200 kcal, good session"); // unchanged
    expect(read("u1").ops).toEqual([]);
    expect(s.changes()).toHaveLength(1);
    tap("Edit note");
    type("Note about this workout", " ");
    tap("Save note");
    expect(screen.getByRole("alert").textContent).toBe("A saved note can't be emptied, only changed.");
  });
  test("a warning sign: the server's words, in focus, kept over a reload until read, and said again for a changed note", async () => {
    const s = await show(isOpen());
    note("chest pain on the last set");
    const stop = await screen.findByRole("alert", { name: "Stop" });
    expect(stop.textContent).toBe("Stop nowSomething in your note, says the server.Call 112OK");
    expect(document.activeElement).toBe(stop);
    await screen.findByText("Training is paused");
    reload();
    await screen.findByRole("alert", { name: "Stop" });
    tap("OK");
    expect(screen.queryByRole("alert", { name: "Stop" })).toBeNull();
    expect(text()).toContain("Training is paused"); // reading it lifts nothing
    note("chest pain on the last two sets");
    await screen.findByRole("alert", { name: "Stop" });
    expect(s.changes()).toHaveLength(2);
  });
  test("support: kept until read, once a workout, however often the note changes", async () => {
    const s = await show(isOpen());
    note("made myself throw up");
    const said = await box("Support").catch(() => screen.findByRole("status", { name: "Support" }));
    expect(said.textContent).toBe("Thank you for telling me, says the server.Call this line.OK");
    expect(document.activeElement).toBe(said);
    reload();
    const again = await screen.findByRole("status", { name: "Support" });
    fireEvent.click(within(again).getByRole("button", { name: "OK" }));
    note("made myself throw up today");
    await synced();
    await waitFor(() => expect(read("u1").ops).toEqual([]));
    expect(s.changes()).toHaveLength(2);
    expect(screen.queryByRole("status", { name: "Support" })).toBeNull();
  });
  test("it is never shown to someone else on this device", async () => {
    const s = await show(isOpen());
    note("made myself throw up");
    await screen.findByRole("status", { name: "Support" });
    cleanup();
    stopSync();
    clearSession();
    s.user = "u2";
    s.today = workout({ local_date: DAY });
    saveSession({ ...SESSION, token: "another" });
    render(<WorkoutPage />);
    await screen.findByRole("button", { name: "Start workout" });
    expect(text()).not.toContain("Thank you for telling me");
    expect(read("u1").said).toHaveLength(1);
  });
  test.each([["Today", <TodayPage key="t" />], ["Food", <FoodPage key="f" />]])("sent from %s: the figures there go, and the page is loaded again", async (_name, page) => {
    const s = await show(isOpen());
    s.offline = true;
    note("made myself throw up");
    cleanup();
    stopSync();
    let go = () => {};
    const put = vi.fn(() => new Promise((r) => (go = () => r({ level: "support", text: "Thank you.", support: "Call this line." }))));
    let loads = 0;
    const first = (now: unknown) => () => (loads++ === 0 ? now : new Promise(() => {})); // the second load never answers
    server({ "GET /dashboard": first(board()), "GET /nutrition/day": first(counted()), "GET /nutrition/food-logs": { meals: [] }, "PUT /workouts/s1/notes": put });
    render(page);
    await waitFor(() => expect(text()).toMatch(/kcal/));
    await waitFor(() => expect(put).toHaveBeenCalled());
    go();
    await screen.findByRole("status", { name: "Support" });
    await waitFor(() => expect(text()).not.toMatch(/kcal/));
    expect(loads).toBe(2);
  });
  test("still there on Today after a reload, with nothing left to send", async () => {
    saveSession({ ...SESSION, token: "a new sign-in" }); // the server has not said yet whose it is
    const asked: (() => void)[] = []; // sending asks who it is, and so does saving today's workout
    const m = { id: "n", sid: "s1", level: "support", text: "Thank you.", support: null, number: "112" };
    localStorage.setItem("ironpath.queue.u1", JSON.stringify({ session: null, ops: [], finished: null, said: [m], once: "s1" }));
    server({ "GET /dashboard": () => board(), "GET /me": () => new Promise((r) => asked.push(() => r({ user_id: "u1", timezone: "Asia/Kolkata" }))) });
    render(<TodayPage />);
    await box("Today's session");
    expect(screen.queryByRole("status", { name: "Support" })).toBeNull();
    asked.forEach((who) => who());
    expect((await screen.findByRole("status", { name: "Support" })).textContent).toBe("Thank you.OK");
  });
  test("refused for another reason: it can be tried again as it is", async () => {
    const s = await show(isOpen());
    s.refuse = (c) => (c.path.endsWith("/notes") ? [422, ""] : null);
    note("fine");
    expect((await box("Needs attention")).textContent).toContain("Your note couldn't be saved.");
    s.refuse = null;
    tap("Try again");
    await synced();
    expect(s.changes().map((c) => c.body)).toEqual([{ text: "fine" }, { text: "fine" }]);
  });
  test("a server without a key refuses it: said, and what was logged after it is not stuck for good", async () => {
    const s = await show(isOpen());
    s.refuse = (c) => (c.path.endsWith("/notes") ? [503, "notes_unavailable"] : null);
    note("fine");
    const need = await box("Needs attention");
    expect(need.textContent).toContain("Notes can't be saved right now.");
    cardio();
    tap("Save walk");
    tap("Remove");
    tap("Yes, remove");
    await synced();
    expect(s.changes().at(-1)!.path).toContain("/cardio/");
  });
});

describe("the 1 to 10 effort", () => {
  test("optional and never preselected; sent with the finish, the same on a retry, and in the summary", async () => {
    const s = await show(isOpen({ cardio: [walked("c1", { intensity: "easy" })] }));
    tap("Finish workout");
    expect(text()).toContain("Only cardio is logged, and finishing still counts this as the planned workout done.");
    expect(screen.getAllByRole("radio")).toHaveLength(10);
    expect(checked()).toEqual([]);
    pick("9");
    s.loseNext = true;
    tap("Yes, finish");
    await waitFor(() => expect(s.changes()).toHaveLength(1));
    online();
    const done = await box("Workout summary");
    expect(done.textContent).toContain("Effort: 9 out of 10");
    expect(done.textContent).toContain("Walk: 20 minutes, easy");
    const [a, b] = s.changes();
    expect(a.body).toMatchObject({ session_rpe: 9 });
    expect(b).toEqual(a);
    expect(s.today.blocked).toBeNull();
  });
  test("left out, or tapped again, sends none", async () => {
    const s = await show(isOpen({ cardio: [walked("c1")] }));
    tap("Finish workout");
    pick("4");
    pick("4");
    tap("Yes, finish");
    const done = await box("Workout summary");
    expect(Object.keys(s.changes()[0].body)).toEqual(["finished_at"]);
    expect(done.textContent).not.toContain("Effort");
  });
  test("stopping sends none", async () => {
    const s = await show(isOpen({ cardio: [walked("c1")] }));
    tap("Finish workout");
    pick("4");
    tap("Keep going");
    tap("Stop without finishing");
    expect(text()).toContain("Your cardio stays saved.");
    tap("Yes, stop");
    await synced();
    expect(Object.keys(s.changes()[0].body)).toEqual(["abandoned_at"]);
  });
});
