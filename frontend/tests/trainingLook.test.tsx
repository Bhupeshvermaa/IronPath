// The training pages as drawn (docs/ui-spec-canvas-2026-12-23.md, the canvas's Workout and Log cardio boards). What they do is in logger, notes and cardioPage.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import CardioPage from "../app/workout/cardio/page";
import WorkoutPage from "../app/workout/page";
import { localAt, longDay } from "../lib/day";
import { countUnsent, stopSync } from "../lib/queue";
import { saveSession } from "../lib/session";
import type { LoggedCardio, Workout } from "../lib/types";
import { fakeApi } from "./fakeApi";
import { fresh, lift, logged, opened, router, session, SESSION, walked, workout } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => router, useSearchParams: () => new URLSearchParams() }));
fresh();
let bad: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  saveSession(SESSION);
  bad = vi.spyOn(console, "error");
});
afterEach(() => {
  expect(bad).not.toHaveBeenCalled();
  cleanup();
  stopSync();
});

const DAY = localAt(new Date(), "Asia/Kolkata").day;
const TWO = { load_mode: "dumbbell", implement_count: 2 } as const;
const isOpen = (over: Partial<Workout> = {}, ...e: Parameters<typeof session>) =>
  workout({ local_date: DAY, state: "in_progress", open_session: session(...(e.length ? e : [opened("Goblet squat", 1)])), ...over });
const text = () => document.body.textContent ?? "";
const button = (name: string | RegExp) => screen.getByRole<HTMLButtonElement>("button", { name });
const tap = (name: string | RegExp) => fireEvent.click(button(name));
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const pick = (name: string) => fireEvent.click(screen.getByRole("radio", { name }));
const minutes = () => screen.getByLabelText<HTMLInputElement>("Minutes").value;
const started = () => screen.getByLabelText<HTMLInputElement>("Started").value;
const synced = () => waitFor(() => expect(countUnsent().n).toBe(0));
async function gym(today = isOpen()) {
  const s = fakeApi(today);
  if (today.open_session) s.keys.set(today.open_session.id, "");
  render(<WorkoutPage />);
  await screen.findByRole("region", { name: "Today's session" });
  return s;
}
async function alone(...entries: LoggedCardio[]) {
  const s = fakeApi(workout({ local_date: DAY, state: "rest_day", planned: null }));
  s.alone = entries;
  render(<CardioPage />);
  await screen.findByRole("region", { name: "Cardio" });
  return s;
}
const css = readFileSync("components/Training.module.css", "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const rule = (name: string) => css.split("}").find((r) => r.split("{")[0].trim() === name)?.split("{")[1] ?? "";
/** The style name without what Vitest or Next adds to it. */
const has = (el: Element | null, name: string) => (el?.getAttribute("class") ?? "").split(" ").some((c) => c === name || c.includes(`_${name}_`));

describe("the header", () => {
  test.each([["Workout", "/", () => gym()], ["Cardio", "/workout", () => alone()]])("%s: the way back and the day, with no switch and no sign out", async (title, back, show) => {
    await show();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(title);
    expect(screen.getByRole("link", { name: "Back" }).getAttribute("href")).toBe(back);
    expect(text()).toContain(longDay(DAY));
    expect(screen.queryByRole("navigation")).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });
});

describe("the cardio form", () => {
  test("eight tiles with an icon each, and nothing chosen", async () => {
    await alone();
    tap("Add cardio");
    const tiles = within(screen.getByRole("group", { name: "Which activity?" })).getAllByRole<HTMLInputElement>("radio");
    expect(tiles.map((t) => t.closest("label")!.textContent)).toEqual(["Walk", "Incline walk", "Run", "Bike ride", "Swim", "Cross trainer", "Stairs", "Other"]);
    const drawn = tiles.map((t) => t.closest("label")!.querySelector("path")?.getAttribute("d"));
    expect(new Set(drawn).size).toBe(8);
    expect(drawn.every(Boolean)).toBe(true);
    expect(screen.getAllByRole<HTMLInputElement>("radio").some((r) => r.checked)).toBe(false);
    expect(minutes()).toBe("");
    expect(screen.getAllByRole("button", { pressed: false }).map((b) => b.textContent)).toEqual(["20 min", "30 min", "45 min"]);
  });
  test.each([["", null, "5"], ["1", null, "6"], ["3", "1", "8"], ["6", "1", "11"], ["12", "7", "17"], ["12.5", "7", "17"], ["598", "593", "600"], ["600", "595", null], ["900", "600", null], ["abc", null, null]])(
    "from %j, − gives %j and + gives %j", async (from, less, more) => {
      await alone();
      tap("Add cardio");
      for (const [name, to] of [["Less time", less], ["More time", more]] as const) {
        type("Minutes", from);
        expect(button(name).disabled).toBe(to === null);
        tap(name);
        expect(minutes()).toBe(to ?? from);
      }
    });
  test("typed minutes are saved as typed, and a tap moves the start time until the user sets it", async () => {
    const s = await alone();
    tap("Add cardio");
    pick("Run");
    tap("30 min");
    expect(screen.getByRole("button", { pressed: true }).textContent).toBe("30 min");
    const first = started();
    expect(first).not.toBe("");
    tap("More time");
    expect([minutes(), started() < first]).toEqual(["35", true]);
    const at = started();
    type("Started", at);
    fireEvent.change(screen.getByLabelText("Started"), { target: { value: first } });
    tap("45 min");
    expect(started()).toBe(first);
    type("Minutes", "12");
    tap("Save run");
    await synced();
    expect(s.changes()[0].body).toMatchObject({ modality: "run", duration_min: 12 });
    expect(s.changes()[0].body).not.toHaveProperty("intensity");
  });
  test.each([["Walk", "Save walk", "Distance or speed (optional)"], ["Incline walk", "Save incline walk", "Distance, incline or speed (optional)"], ["Run", "Save run", "Distance, incline or speed (optional)"],
    ["Bike ride", "Save bike ride", "Distance or speed (optional)"], ["Swim", "Save swim", "Distance (optional)"], ["Cross trainer", "Save cross trainer session", "Distance (optional)"],
    ["Stairs", "Save stair session", null], ["Other", "Save activity", "Distance (optional)"]])("%s: %s, and only its own details", async (name, save, details) => {
    await alone();
    tap("Add cardio");
    expect(button("Save cardio")).toBeTruthy();
    expect(text()).not.toMatch(/\(optional\)(?!Easy)/);
    pick(name);
    expect(button(save)).toBeTruthy();
    if (details) expect(button(details).getAttribute("aria-expanded")).toBe("false");
    else expect(text()).toContain("No extra details for this activity.");
    expect(text()).not.toMatch(/calorie|kcal|\bsteps\b/i);
  });
  test("details: closing them keeps what was typed, and a mistake in them opens them", async () => {
    const s = await alone();
    tap("Add cardio");
    pick("Walk");
    tap("20 min");
    tap(/^Distance or speed/);
    type(/^Distance/, "x");
    tap(/^Distance or speed/);
    expect(screen.queryByLabelText(/^Distance/)).toBeNull();
    tap("Save walk");
    expect(screen.getByRole("alert").textContent).toBe("Use a number for the distance.");
    expect(has(screen.getByRole("alert"), "wrong")).toBe(true);
    type(/^Distance/, "1.5");
    tap(/^Distance or speed/);
    tap("Save walk");
    await synced();
    expect(s.changes()[0].body.distance_km).toBe(1.5);
  });
  test("an edit opens what it already has: details and note", async () => {
    await alone(walked("a", { workout_session_id: null, capture_method: "form", distance_km: 2, notes: "easy one" }));
    tap(/^Edit Walk/);
    expect(screen.getByLabelText<HTMLInputElement>(/^Distance/).value).toBe("2");
    expect(screen.getByLabelText<HTMLTextAreaElement>("Note (optional)").value).toBe("easy one");
    expect(screen.queryByRole("button", { name: /Add a note/ })).toBeNull();
    expect(button("Save change")).toBeTruthy(); // not "Save walk": it changes one
  });
  test("how hard: a second tap clears it; pain and a note open side by side and don't hide each other", async () => {
    await alone();
    tap("Add cardio");
    pick("Hard");
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "Hard" }).checked).toBe(true);
    pick("Hard");
    expect(screen.getByRole<HTMLInputElement>("radio", { name: "Hard" }).checked).toBe(false);
    expect(button("Something hurt?").parentElement).toBe(button("Add a note to this cardio").parentElement);
    tap("Something hurt?");
    tap("Add a note to this cardio");
    expect(screen.getByLabelText("Note (optional)")).toBeTruthy();
    expect(screen.getByLabelText("Where does it hurt?")).toBeTruthy();
  });
});

describe("the workout", () => {
  const mark = (words: string) => screen.getByText(words, { selector: "p" });
  test("a set says where it is, in words with a sign of its own", async () => {
    const s = await gym();
    expect(mark("Synced").querySelector("path")!.getAttribute("d")).toMatch(/^M3 9/); // the tick
    const signs = [mark("Synced").querySelector("path")!.getAttribute("d")];
    s.offline = true;
    const log = () => {
      type("Weight (kg)", "20");
      type("Reps", "10");
      tap("Save set");
    };
    tap("Log a set of Goblet squat");
    log();
    signs.push((await screen.findByText("Saved on device", { selector: "p" })).querySelector("path")!.getAttribute("d"));
    s.offline = false;
    s.refuse = (c) => (c.path.includes("/sets/") ? [422, "bad"] : null);
    fireEvent(window, new Event("online"));
    await screen.findByRole("region", { name: "Needs attention" });
    const refused = mark("Needs attention");
    expect(has(refused, "attention")).toBe(true);
    signs.push(refused.querySelector("path")!.getAttribute("d"));
    expect(new Set(signs).size).toBe(3);
    expect(document.querySelectorAll("[class*='stop']")).toHaveLength(0); // Sindoor is for a stop only
  });
  test("a mistake is bold words with the coach's mark", async () => {
    await gym();
    tap("Log a set of Goblet squat");
    tap("Save set");
    const alert = screen.getByRole("alert");
    expect([alert.textContent, has(alert, "wrong"), alert.querySelector("svg") !== null]).toEqual(["Add the weight.", true, true]);
  });
  test("the inputs are plain numbers: per hand, a slab, seconds", async () => {
    await gym(isOpen({}, opened("Press", 0, { exercise: lift("Press", TWO) })));
    tap("Log a set of Press");
    expect(screen.getAllByRole("textbox")).toHaveLength(2);
    type("Weight in each hand (kg)", "12.5");
    expect(text()).toContain("25 kg in total");
    expect(text()).not.toMatch(/over coach|Same as coach|Light|Heavy|Left leg|stopwatch|Rest timer/);
  });
  test("the footer has both ways to end, stands last, and is the only one", async () => {
    await gym();
    const foot = button("Finish workout").closest("[class*='foot']")!;
    expect(foot.contains(button("Stop without finishing"))).toBe(true);
    const page = foot.parentElement!;
    expect(page.lastElementChild).toBe(foot);
    expect(foot.compareDocumentPosition(screen.getByRole("link", { name: "Log cardio outside this workout" }))).toBe(Node.DOCUMENT_POSITION_PRECEDING);
  });
  test("asked to finish or stop, the question gets the focus, which brings it into view", async () => {
    await gym();
    tap("Finish workout");
    expect(document.activeElement).toBe(screen.getByRole("group", { name: "Finish this workout?" }));
    tap("Keep going");
    tap("Stop without finishing");
    expect(document.activeElement).toBe(screen.getByRole("group", { name: "Stop without finishing?" }));
  });
  test("while training is blocked: no target, no tag, and the sets stay", async () => {
    await gym(isOpen({ blocked: "on_hold" }, opened("Goblet squat", 0, { sets: [logged("a", { load: 20, reps: 10 })] })));
    expect(text()).toContain("Set 1: ");
    expect(text()).not.toContain("17.5 kg");
    expect(screen.queryByText("Coach")).toBeNull();
  });
});

describe("the styles", () => {
  test("sizes from the board", () => {
    expect(rule(".choices.tiles > div")).toContain("repeat(4, minmax(0, 1fr))");
    expect(rule(".choices.tiles label")).toMatch(/min-height: 74px/);
    expect(rule(".stepper button")).toMatch(/width: 56px; min-height: 56px;.*border-radius: 14px/);
    expect(rule(".save button")).toMatch(/min-height: 56px; border-radius: 14px/);
    expect(rule(".exercises h3")).toContain("font-size: 1.375rem"); // 22px: approved 27 Dec
  });
  test("how hard is white when chosen, an activity green", () => {
    expect(readFileSync("app/globals.css", "utf8")).toContain("--segment: #ffffff; --on-segment: #13233a;");
    expect(rule(".choices.hard label:has(input:checked)")).toContain("background: var(--segment)");
    expect(rule(".choices.tiles label:has(input:checked)")).toContain("background: var(--action)");
  });
  test("the footers stick, and the workout's gives way to any open form or question", () => {
    expect(rule(".save, .foot")).toMatch(/position: sticky; bottom: 0/);
    expect(rule('.page:has(form, fieldset, [role="group"]) .foot')).toContain("position: static");
  });
  test("an unseen radio still covers its tile and shows the focus", () => {
    expect(rule(".choices input")).toMatch(/inset: 0; width: 100%; height: 100%/);
    expect(rule(".choices label:has(input:focus-visible)")).toContain("outline: 3px solid var(--ring)");
  });
  test("no Sindoor here", () => expect(css).not.toMatch(/--stop|--on-stop/));
});
