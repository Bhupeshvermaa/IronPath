import { render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { FoodCard } from "../components/FoodCard";
import { SafetyBanner } from "../components/SafetyBanner";
import { TodayCard } from "../components/TodayCard";
import type { Food } from "../lib/types";
import { food, fresh, today } from "./helpers";

fresh();
const text = () => document.body.textContent ?? "";

describe("Today's session", () => {
  test("ready: name, minutes and exercises, and nothing to press yet", () => {
    render(<TodayCard today={today()} />);
    expect(text()).toContain("Full body B");
    expect(text()).toContain("38 min, 5 exercises");
    expect(screen.queryByRole("button")).toBeNull();
  });
  test("one exercise, and minutes the plan doesn't know", () => {
    render(<TodayCard today={today({ planned: { ref: "p", name: "Legs", est_minutes: null, exercise_count: 1 } })} />);
    expect(text()).toContain("Legs1 exercise");
    expect(text()).not.toMatch(/null|min/);
  });
  test.each([["in_progress", "Workout in progress"], ["done", "Workout done for today"]])("%s keeps the session's name", (state, said) => {
    render(<TodayCard today={today({ state })} />);
    expect(text()).toContain(said);
    expect(text()).toContain("Full body B: 38 min");
  });
  test("a rest day, with the server's note", () => {
    render(<TodayCard today={today({ state: "rest_day", planned: null, notes: ["The server's note."] })} />);
    expect(text()).toContain("Rest day");
    expect(text()).toContain("The server's note.");
    expect(screen.queryByRole("link", { name: "Set up your plan" })).toBeNull();
  });
  test("no plan: a link to set it up, in place of the server's note", () => {
    render(<TodayCard today={today({ state: "not_started", planned: null, notes: ["Start your plan first."] })} />);
    expect(text()).toContain("No plan started yet");
    expect(screen.getByRole("link", { name: "Set up your plan" }).getAttribute("href")).toBe("/setup");
    expect(text()).not.toContain("Start your plan first.");
  });
  test.each([
    ["on_hold", "Training is paused"], ["clearance_pending", "Waiting for a doctor's OK"],
    ["pregnancy", "No training plan right now"], ["no_safe_exercises", "No safe exercises to suggest"],
  ])("%s says why and never shows a session, even if one is sent", (why, said) => {
    for (const state of [why, "in_progress", "done"]) {
      const { unmount } = render(<TodayCard today={today({ state, blocked: why, notes: ["Please see a doctor."] })} />);
      expect(text()).toContain(said);
      expect(text()).toContain("Please see a doctor.");
      expect(text()).not.toContain("Full body B");
      unmount();
    }
  });
  test.each([
    today({ state: "deload" }), today({ state: "toString" }), today({ blocked: "new_rule" }), today({ blocked: "on_hold" }),
    today({ state: "done", blocked: "new_rule" }), today({ planned: null }), today({ state: "on_hold" }),
  ])("a state it doesn't know shows no session (%#)", (t) => {
    render(<TodayCard today={t} />);
    expect(text()).toContain("Update needed");
    expect(text()).not.toMatch(/Full body B|deload|new_rule/);
  });
});

describe("Food today", () => {
  test("an estimate looks like one, and what's left is the server's own line", () => {
    render(<FoodCard food={food()} />);
    expect(text()).toContain("≈ 321 kcal (288 to 354)");
    expect(text()).toContain("1 meal logged. Estimate.");
    expect(text()).toContain("Protein ≈ 21 g (19 to 24)");
    expect(text()).toContain("About 1,529 kcal left (coach target 1,850 kcal)");
    expect(text()).toContain("About 25 g of fat left");
  });
  test("the user's own target is not the coach's, also for a screen reader", () => {
    render(<FoodCard food={food({ remaining: { ...food().remaining, set_by: "user" } })} />);
    expect(text()).toContain("About 1,529 kcal left (your own target 1,850 kcal)");
    expect(screen.getByRole("list", { name: "Left of your own target for today" })).toBeTruthy();
    expect(document.body.innerHTML).not.toMatch(/coach/i);
  });
  test.each([undefined, "dietitian"])("set by %s: nobody is credited", (set_by) => {
    render(<FoodCard food={food({ remaining: { ...food().remaining, set_by } })} />);
    expect(text()).toContain("About 1,529 kcal left (today's target 1,850 kcal)");
    expect(screen.getByRole("list", { name: "Left of today's target" })).toBeTruthy();
    expect(document.body.innerHTML).not.toMatch(/coach|own/i);
  });
  test("empty", () => {
    render(<FoodCard food={food({ state: "empty", meals_logged: 0, estimated: null, notes: ["Nothing is logged for this day yet."] })} />);
    expect(text()).toContain("No meals logged");
    expect(text()).not.toContain("≈");
  });
  test("partial says what it left out", () => {
    const f = food({ meals_logged: 2, uncounted_count: 1, remaining: { kcal: { target: 1850, text: "Up to about 1,562 kcal left" } } });
    render(<FoodCard food={{ ...f, estimated: { ...f.estimated!, partial: true } }} />);
    expect(text()).toContain("Estimate for the foods we can count.");
    expect(text()).toContain("1 entry isn't counted.");
    expect(text()).toContain("Up to about 1,562 kcal left");
  });
  test("nothing countable gives no figure", () => {
    render(<FoodCard food={food({ meals_logged: 2, uncounted_count: 2, estimated: null, remaining: null })} />);
    expect(text()).toContain("2 meals logged");
    expect(text()).toContain("2 entries aren't counted.");
    expect(text()).not.toContain("kcal");
  });
  test("over the target is said in the server's words", () => {
    render(<FoodCard food={food({ remaining: { kcal: { target: 1850, text: "About 300 kcal above today's target" } } })} />);
    expect(text()).toContain("About 300 kcal above today's target");
  });
  test("calories only shows no macros left", () => {
    render(<FoodCard food={food({ target_state: "calories_only", remaining: { kcal: { target: 1850, text: "About 1,529 kcal left" } } })} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
  });
  test("paused and not started show no target", () => {
    const { unmount } = render(<FoodCard food={food({ target_state: "paused", remaining: null, notes: ["Your targets are paused."] })} />);
    expect(text()).toContain("Your targets are paused.");
    expect(text()).not.toContain("coach target");
    unmount();
    render(<FoodCard food={food({ target_state: "not_started", remaining: null })} />);
    expect(text()).toContain("No food target started yet.");
  });
  test("supportive mode shows no figure or food-figure word, even if figures are sent", () => {
    for (const f of [{ state: "supportive", meals_logged: 2 }, { ...food({ meals_logged: 2, notes: ["1,850 kcal"] }), state: "supportive" }]) {
      const { unmount } = render(<FoodCard food={f as Food} />);
      expect(text()).toBe("Food today2 meals logged");
      unmount();
    }
  });
  test.each([food({ state: "fasting" }), food({ target_state: "new" })])("a state it doesn't know shows no figure (%#)", (f) => {
    render(<FoodCard food={f} />);
    expect(text()).toContain("Update needed");
    expect(text()).not.toContain("kcal");
  });
});

describe("Safety banner", () => {
  const show = (...codes: (string | null)[]) =>
    render(<SafetyBanner safety={{ emergency_number: "112", holds: codes.map((reason_code, i) => ({ ref: `${i}`, value: { pattern: null, reason_code } })) }} />);
  const reasons = () => screen.getAllByRole("listitem").map((li) => li.textContent);

  test("one hold, with a number to call", () => {
    show("S1_CHEST_PAIN");
    expect(reasons()).toEqual(["Chest pain"]);
    expect(screen.getByRole("link", { name: "Call 112" }).getAttribute("href")).toBe("tel:112");
    expect(screen.getByRole("alert")).toBeTruthy();
  });
  test("joined codes are split, and the same reason is said once", () => {
    show("S1_CHEST_PAIN,S1_FAINTING", "NOTE,S1_FAINTING", "SET_CHEST_PAIN", "CARDIO_SEVERE_PAIN");
    expect(reasons()).toEqual(["Chest pain", "Fainting or feeling faint", "Severe pain"]);
  });
  test("a code with no wording still shows the hold, never the code", () => {
    for (const code of ["S2_RED", "S1_BRAND_NEW", "", null, "MEAL"]) {
      const { unmount } = show(code);
      expect(reasons()).toEqual(["A symptom you told us about"]);
      expect(text()).not.toMatch(/[A-Z]{2,}|_/);
      unmount();
    }
  });
});
