// Loading a barbell in the set form (design C). What a set is checked and stored as is in sets.test.ts and logger.test.tsx.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import WorkoutPage from "../app/workout/page";
import { localAt } from "../lib/day";
import { keepBar } from "../lib/plates";
import { countUnsent, stopSync } from "../lib/queue";
import { saveSession } from "../lib/session";
import type { Next, OpenExercise, Workout } from "../lib/types";
import { fakeApi } from "./fakeApi";
import { fresh, lift, logged, next, opened, router, session, SESSION, workout } from "./helpers";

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
const target = (over: Partial<Next> = {}) => next({ text: "45 kg, 2 sets of 6 to 8 reps", load_kg: 45, load_unit: "kg", set_loads: null, ...over });
const squat = (over: Partial<OpenExercise> = {}) => opened("Back squat", 0, { exercise: lift("Back squat", { load_mode: "barbell", implement_count: null }), next: target(), last_time: null, ...over });
const text = () => document.body.textContent ?? "";
const button = (name: string | RegExp) => screen.getByRole<HTMLButtonElement>("button", { name });
const tap = (name: string | RegExp) => fireEvent.click(button(name));
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const loader = () => screen.queryByRole("group", { name: "Load the bar" });
const words = () => within(loader()!).getAllByText(/./, { selector: "[aria-live] p" }).map((p) => p.textContent);
const add = (...kg: number[]) => kg.forEach((p) => tap(`Add ${p} kg to each side`));
const off = "Take one off: remove the lightest pair";
const synced = () => waitFor(() => expect(countUnsent().n).toBe(0));
const cls = (el: Element, name: string) => (el.getAttribute("class") ?? "").includes(name);
async function show(e: OpenExercise = squat(), over: Partial<Workout> = {}) {
  const s = fakeApi(workout({ local_date: DAY, state: "in_progress", open_session: session(e), ...over }));
  s.keys.set("s1", "");
  render(<WorkoutPage />);
  await screen.findByRole("region", { name: "Today's session" });
  return s;
}
async function open(...a: Parameters<typeof show>) {
  const s = await show(...a);
  tap("Log a set of Back squat");
  return s;
}

describe("loading", () => {
  test("nothing counts until a plate or Just the bar is tapped, and the coach's weight is never filled in", async () => {
    const s = await open();
    expect(words()).toEqual(["Nothing loaded", "Tap a plate, or Just the bar"]);
    expect(screen.queryByLabelText(/^Weight/)).toBeNull();
    type("Reps", "8");
    tap("Save set");
    expect(screen.getByRole("alert").textContent).toBe("Load the bar, or tap Just the bar.");
    expect(s.changes()).toHaveLength(0);
    add(10);
    expect(screen.queryByRole("alert")).toBeNull();
  });
  test("plates go on in pairs, the lightest comes off first, and the last one leaves nothing loaded", async () => {
    await open();
    add(2.5, 10);
    expect(words()).toEqual(["45 kg", "12.5 kg on each side", "Same as coach"]);
    expect(screen.getByRole("img", { name: "20 kg bar, 12.5 kg on each side" }).textContent).toBe("102.5");
    tap(off);
    expect(words()).toEqual(["40 kg", "10 kg on each side", "5 kg under coach"]);
    tap(off);
    expect(words()[0]).toBe("Nothing loaded");
    expect(button(off).disabled).toBe(true);
  });
  test("just the bar is a weight, and a second tap takes it back", async () => {
    const s = await open();
    tap("Just the bar");
    expect(words()).toEqual(["20 kg", "Empty bar", "25 kg under coach"]);
    tap("Just the bar");
    expect(words()[0]).toBe("Nothing loaded");
    tap("Just the bar");
    type("Reps", "12");
    tap("Save set");
    await synced();
    expect(s.changes()[0].body).toMatchObject({ load: 20, load_unit: "kg", reps: 12 });
  });
  test("after saving, the plates stay and the reps don't: nothing is saved again without new reps", async () => {
    const s = await open();
    add(10, 2.5);
    type("Reps", "8");
    tap("Save set");
    await synced();
    expect(s.changes()[0].body).toMatchObject({ load: 45, load_unit: "kg", reps: 8, set_index: 1 });
    expect(words()[0]).toBe("45 kg");
    expect(screen.getByLabelText<HTMLInputElement>("Reps").value).toBe("");
    expect(document.activeElement).toBe(screen.getByLabelText("Reps"));
    tap("Save set");
    expect(screen.getByRole("alert").textContent).toBe("Add the reps.");
    type("Reps", "7");
    tap("Save set");
    await synced();
    expect(s.changes().map((c) => [c.body.load, c.body.reps])).toEqual([[45, 8], [45, 7]]);
  });
  test("two of the same plate are drawn twice and named once", async () => {
    await open();
    add(20, 20);
    const picture = screen.getByRole("img", { name: /on each side/ });
    expect(picture.querySelectorAll("g")).toHaveLength(2);
    expect([...picture.querySelectorAll("text")].map((t) => t.textContent)).toEqual(["2×20"]);
    add(2.5, 1.25);
    const [plates, numbers] = ["g", "text"].map((q) => [...picture.querySelectorAll(q)]);
    expect(numbers.map((t) => t.textContent)).toEqual(["2×20", "2.5", "1.25"]);
    expect(plates.at(-1)!.compareDocumentPosition(numbers[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy(); // over the plates, never half covered
  });
  test("a full side takes no more, and says to type the weight", async () => {
    await open();
    add(20, 20, 20, 10);
    expect(button("Add 20 kg to each side").disabled).toBe(true);
    expect(button("Add 10 kg to each side").disabled).toBe(false);
    expect(text()).toContain("At most 7 plates and 80 kg on each side here. For more, type the weight.");
  });
});

describe("the bar", () => {
  test("20 or 15 kg: the total follows, and an unloaded bar stays no weight", async () => {
    await open();
    tap("20 kg bar, change to 15 kg");
    expect(words()[0]).toBe("Nothing loaded");
    add(10);
    expect(words()[0]).toBe("35 kg");
    tap("15 kg bar, change to 20 kg");
    expect(words()[0]).toBe("40 kg");
  });
  test("the one last saved is offered next time, not one only tried", async () => {
    await open();
    tap("20 kg bar, change to 15 kg");
    tap("Close");
    tap("Log a set of Back squat");
    expect(button("20 kg bar, change to 15 kg")).toBeTruthy();
    tap("20 kg bar, change to 15 kg");
    add(5);
    type("Reps", "5");
    tap("Save set");
    await synced();
    cleanup();
    stopSync();
    await open();
    expect(button("15 kg bar, change to 20 kg")).toBeTruthy();
    expect(words()[0]).toBe("Nothing loaded");
  });
  test("someone else's bar is not used", async () => {
    keepBar("someone", "Back squat", 15);
    await open();
    expect(button("20 kg bar, change to 15 kg")).toBeTruthy();
  });
});

describe("beside the coach", () => {
  test("over is in the coach's colour, same and under are not", async () => {
    await open();
    add(10);
    expect(cls(screen.getByText("5 kg under coach"), "over")).toBe(false);
    add(2.5);
    expect(cls(screen.getByText("Same as coach"), "over")).toBe(false);
    add(1.25);
    expect(cls(screen.getByText("2.5 kg over coach"), "over")).toBe(true);
    expect(button("Save set").disabled).toBe(false);
  });
  test.each<[string, Partial<OpenExercise>, Partial<Workout>]>([
    ["training is blocked", {}, { blocked: "on_hold" }], ["there is no target", { next: null }, {}], ["there is no weight", { next: target({ load_kg: null }) }, {}],
    ["the weight is in lb", { next: target({ load_unit: "lb" }) }, {}], ["the sets differ", { next: target({ set_loads: [45, 40] }) }, {}], ["an older copy has none", { next: next() }, {}]])(
    "no line when %s", async (_why, over, day) => {
      await show(squat({ ...over, sets: [logged("a", { load: 40, load_kg: 40 })] }), day);
      if (day.blocked) {
        expect(screen.queryByRole("button", { name: "Log a set of Back squat" })).toBeNull();
        tap("Edit set 1 of Back squat");
        tap("Use plates");
      } else tap("Log a set of Back squat");
      if (!day.blocked) add(10);
      expect(words()[0]).toBe("40 kg");
      expect(text()).not.toMatch(/(over|under|as) coach/);
    });
  test("nor for a warm-up", async () => {
    await open();
    add(5);
    expect(text()).toContain("15 kg under coach");
    fireEvent.click(screen.getByLabelText("Warm-up set"));
    expect(text()).not.toContain("under coach");
  });
  test("a typed barbell weight is compared too, but not in lb; a dumbbell isn't yet", async () => {
    await open();
    tap("Type the weight");
    type(/^Weight, bar included/, "47.3");
    expect(text()).toContain("2.3 kg over coach");
    fireEvent.click(screen.getByLabelText("lb"));
    type(/^Weight, bar included/, "100");
    expect(text()).not.toContain("over coach");
    cleanup();
    await show(opened("Goblet squat", 0, { next: target() }));
    tap("Log a set of Goblet squat");
    type("Weight (kg)", "50");
    expect(text()).not.toContain("over coach");
    expect(screen.queryByRole("button", { name: "Use plates" })).toBeNull();
  });
});

describe("typing instead", () => {
  const box = () => screen.getByLabelText<HTMLInputElement>(/^Weight, bar included/);
  test("the total goes along both ways", async () => {
    const s = await open();
    add(10, 2.5);
    tap("Type the weight");
    expect([loader(), box().value]).toEqual([null, "45"]);
    type(/^Weight, bar included/, "100");
    tap("Use plates");
    expect(words()).toEqual(["100 kg", "40 kg on each side", "55 kg over coach"]);
    tap("Type the weight");
    type(/^Weight, bar included/, "61.3");
    type("Reps", "3");
    tap("Save set");
    await synced();
    expect(s.changes()[0].body).toMatchObject({ load: 61.3, load_unit: "kg" });
    expect(box().value).toBe(""); // a typed number empties, as before
  });
  test.each([["47.3", "kg", "a 20 kg bar and the plates here can't make it exactly"], ["45", "lb", "The plates here are in kg"], ["x", "kg", "can't make it exactly"]])("%s %s is never rounded to plates", async (weight, unit, why) => {
    await open();
    tap("Type the weight");
    fireEvent.click(screen.getByLabelText(unit));
    type(/^Weight, bar included/, weight);
    tap("Use plates");
    expect([loader(), box().value]).toEqual([null, weight]);
    expect(screen.getByRole("alert").textContent).toContain(why);
    type(/^Weight, bar included/, "");
    expect(screen.queryByRole("alert")).toBeNull();
    tap("Use plates");
    expect(words()[0]).toBe("Nothing loaded");
    add(10);
    type("Reps", "5");
    expect(words()[0]).toBe("40 kg");
  });
  test("from lb, a cleared number and plates are saved in kg", async () => {
    const s = await open(squat({ last_time: { text: "x", sets: [{ load_unit: "lb" }] } }));
    expect(loader()).toBeNull(); // last marked in lb: it starts as a number
    expect(screen.getByLabelText<HTMLInputElement>("lb").checked).toBe(true);
    tap("Use plates");
    add(10);
    type("Reps", "5");
    tap("Save set");
    await synced();
    expect(s.changes()[0].body).toMatchObject({ load: 40, load_unit: "kg" });
  });
  test.each([[47.3, "kg"], [45, "kg"], [100, "lb"]])("an edit of %s %s opens as that number and saves it unchanged", async (load, unit) => {
    const s = await show(squat({ sets: [logged("a", { load, load_unit: unit, load_kg: load })] }));
    tap("Edit set 1 of Back squat");
    expect([loader(), box().value]).toEqual([null, String(load)]);
    type("Reps", "9");
    tap("Save change");
    await synced();
    expect(s.changes()[0].body).toMatchObject({ load, load_unit: unit, reps: 9, replaces_set_id: "a" });
  });
});

describe("the look", () => {
  const css = readFileSync("components/PlateLoader.module.css", "utf8");
  test("sizes from the board", () => {
    expect(css).toMatch(/\.total \{ font-size: 2\.875rem; \}/); // 46px
    expect(css).toMatch(/\.total, \.none \{[^}]*font-weight: 800; font-stretch: 118%/);
    expect(css).toMatch(/\.rack button \{ width: 52px; min-height: 52px/);
    expect(css).toMatch(/\.over \{ color: var\(--coach\)/);
  });
  test("every control is a button that says what it does, and none sends the form", async () => {
    await open();
    const all = within(loader()!).getAllByRole<HTMLButtonElement>("button");
    expect(all.map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["20 kg bar, change to 15 kg", off, ...[20, 15, 10, 5, 2.5, 1.25].map((p) => `Add ${p} kg to each side`), "Just the bar"]);
    expect(all.every((b) => b.type === "button")).toBe(true);
  });
});
