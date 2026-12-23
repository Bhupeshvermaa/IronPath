import { render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { ReadinessCard } from "../components/ReadinessCard";
import type { Readiness } from "../lib/types";
import { fresh, ready } from "./helpers";

vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams() }));
fresh();
const text = () => document.body.textContent ?? "";
const show = (r?: Readiness) => render(<ReadinessCard readiness={r} />);
const items = () => screen.queryAllByRole("listitem").map((l) => l.textContent);
const yellow = (...reasons: string[]) => ({ value: { level: "yellow", reasons } });
const VERDICT = /easier day|recovered|fewer sets/;

test("nothing told is not green: it asks", () => {
  show(ready({}, { state: "check_in", estimate: null }));
  expect(screen.getByText("Nothing logged for today yet")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Log your sleep" }).getAttribute("href")).toBe("/log");
  expect(text()).not.toMatch(VERDICT);
});

test("no sign of tiredness: said about what was told, never as fit to train", () => {
  show(ready({ sleep_hours: 7.5, energy: 4, stress: 2, sleep_quality: 3, sleep_fragmented: false, max_soreness: 0 }));
  expect(screen.getByText("Nothing you've told us suggests an easier day")).toBeTruthy();
  expect(items()).toEqual(["Slept 7.5 hours", "Unbroken sleep", "Sleep quality 3 of 5", "Energy 4 of 5", "Stress 2 of 5", "Soreness 0 of 10"]);
  expect(text()).not.toMatch(/green|yellow|ready to|fit|good|great|fully|fewer/i);
});

test.each([
  ["SLEEP_LT_6H", "You slept less than 6 hours."], ["FRAGMENTED_SLEEP_LT_7H", "Your sleep was broken, and under 7 hours."],
  ["LOW_ENERGY", "You told us your energy is low."], ["SORE_PLANNED_MUSCLE", "You told us you're very sore."],
  ["HIGH_STRESS_SHORT_SLEEP", "Your stress is high, and you slept less than 7 hours."],
])("%s in words", (code, said) => {
  show(ready({ sleep_fragmented: true }, { estimate: yellow(code) }));
  expect(screen.getByText("You're not fully recovered today")).toBeTruthy();
  expect(screen.getByText(said)).toBeTruthy();
  expect(items()).toEqual(["Broken sleep"]);
  expect(text()).not.toMatch(/_|yellow|fewer sets/);
});

test("lighter targets are named only when the server says there are some", () => {
  show(ready({ sleep_hours: 5 }, { estimate: yellow("SLEEP_LT_6H", "LOW_ENERGY"), lighter_session: true }));
  expect(text()).toContain("fewer sets, and you stop each set with at least 3 reps left.");
  expect(text()).toContain("your energy is low");
});

test("facts alone: no verdict, even if one arrives by mistake", () => {
  show(ready({ sleep_hours: 8 }, { state: "told_only", estimate: yellow("SLEEP_LT_6H"), lighter_session: true }));
  expect(items()).toEqual(["Slept 8 hours"]);
  expect(text()).not.toMatch(VERDICT);
});

describe("an answer it can't read shows no verdict", () => {
  test.each([
    undefined, ready({}, { state: "resting" }), ready({}, { state: "toString" }), ready({ energy: 1 }, { estimate: null }),
    ready({ energy: 1 }, { estimate: yellow() }), ready({ energy: 1 }, { estimate: yellow("LOW_ENERGY", "NEW_ONE") }),
    ready({ energy: 1 }, { estimate: yellow("toString") }), ready({ energy: 1 }, { estimate: { value: { level: "red", reasons: ["SAFETY_RED"] } } }),
    ready({ energy: 1 }, { estimate: { value: { level: "red", reasons: ["LOW_ENERGY"] } } }),
    ready({ energy: 1 }, { estimate: { value: { level: "green", reasons: ["LOW_ENERGY"] } } }),
    { state: "check_in", estimate: null, sleep_hours: null } as unknown as Readiness, // the older server
  ])("%#", (r) => {
    show(r);
    expect(text()).toContain("Update needed");
    expect(text()).not.toMatch(/_|easier|recovered/);
  });
});
