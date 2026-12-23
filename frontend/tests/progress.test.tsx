import { render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { ProgressCard } from "../components/ProgressCard";
import type { Progress } from "../lib/types";
import { api, board, fresh, router, SESSION, WAIST, weight } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => router, useSearchParams: () => new URLSearchParams() }));
fresh();
const text = () => document.body.textContent ?? "";
const show = (w: Progress["weight"], waist: Progress["waist"] = null) =>
  render(<ProgressCard progress={{ weight: w, waist }} today="2026-12-23" />);
const trend = (value: number) => ({ value, unit: "%/week", as_of: "2026-12-22" });

describe("Progress", () => {
  test.each([
    [-0.62, "Falling about 0.6% a week"], [0.34, "Rising about 0.3% a week"], [-1, "Falling about 1.0% a week"],
    [0, "About level"], [-0.04, "About level"], [0.04, "About level"],
  ])("a trend of %s", (value, said) => {
    show(weight({ trend: trend(value) }));
    expect(screen.getByText(said)).toBeTruthy();
    expect(text()).toContain("Morning weight, 9 readings, latest 22 Dec");
    expect(text()).not.toMatch(/-|good|great|well done|bad|on track/i);
  });
  test("post-workout weights are named as such", () => {
    show(weight({ series: "post_workout" }));
    expect(text()).toContain("Post-workout weight, 9 readings");
    expect(text()).not.toContain("Morning");
  });
  test("too few readings: what there is and what a trend needs, with no trend", () => {
    show(weight({ state: "insufficient_data", trend: null, readings: 2, days_covered: 3 }));
    expect(screen.getByText("Not enough weigh-ins for a trend yet")).toBeTruthy();
    expect(text()).toContain("2 morning readings over 3 days. A trend needs at least 4 over at least 10 days.");
    expect(text()).not.toMatch(/%|Falling|Rising|level/);
  });
  test("too few post-workout readings are named as such too", () => {
    show(weight({ state: "insufficient_data", series: "post_workout", trend: null, readings: 2, days_covered: 3 }));
    expect(text()).toContain("2 post-workout readings over 3 days.");
  });
  test("one reading, and one day", () => {
    show(weight({ state: "insufficient_data", trend: null, readings: 1, days_covered: 1 }));
    expect(text()).toContain("1 morning reading over 1 day. A trend");
  });
  test("no readings the trend can use is not the same as no weight", () => {
    show(weight({ state: "no_readings", series: null, trend: null, readings: 0, days_covered: 0 }));
    expect(screen.getByText("No recent morning or post-workout weigh-ins")).toBeTruthy();
    expect(text()).not.toMatch(/0|no weight/i);
  });
  test("the waist, with its day and the year when it is an old one", () => {
    show(weight(), WAIST);
    expect(screen.getByText("Waist 88 cm, 19 Dec")).toBeTruthy();
    show(weight(), { value: 34.5, unit: "in", as_of: "2025-11-02" });
    expect(screen.getByText("Waist 34.5 in, 2 Nov 2025")).toBeTruthy();
  });
  test("no waist reading: no waist line", () => {
    show(weight());
    expect(text()).not.toContain("Waist");
  });
});

describe("Progress, the latest weight", () => {
  const latest = (series: string, over = {}) => ({ value: 71.4, unit: "kg", series, as_of: "2026-12-23", ...over });
  test.each([
    ["morning_fasted", "Latest: 71.4 kg, morning, 23 Dec"], ["post_workout", "Latest: 71.4 kg, post-workout, 23 Dec"],
    ["evening", "Latest: 71.4 kg, evening, 23 Dec"], ["unspecified", "Latest: 71.4 kg, 23 Dec"],
  ])("%s", (series, said) => {
    show(weight({ state: "no_readings", series: null, trend: null, latest: latest(series) }));
    expect(screen.getByText(said)).toBeTruthy();
    expect(screen.getByText("No recent morning or post-workout weigh-ins")).toBeTruthy();
  });
  test.each([null, undefined, latest("toString"), latest("evening", { unit: "lb" })])("none, or one it can't read: no line (%#)", (l) => {
    show(weight({ latest: l }));
    expect(text()).not.toContain("Latest");
    expect(text()).toContain("Falling");
  });
});

describe("Progress in supportive mode", () => {
  test("the waist only, even if weight figures arrive by mistake", () => {
    show(weight({ state: "withheld", latest: { value: 71.4, unit: "kg", series: "evening", as_of: "2026-12-23" } }), WAIST);
    expect(text()).toBe("ProgressWaist 88 cm, 19 Dec");
  });
  test("with no waist there is no card", () => {
    show(weight({ state: "withheld" }));
    expect(text()).toBe("");
  });
});

describe("Progress, an answer it can't read", () => {
  test.each([
    weight({ state: "paused" }), weight({ state: "toString" }), weight({ series: "evening" }), weight({ series: "toString" }),
    weight({ series: null }), weight({ trend: null }), weight({ trend: { value: -0.5, unit: "kg/week", as_of: "2026-12-22" } }),
    weight({ readings: null }), weight({ state: "insufficient_data", trend: null, days_covered: null }),
  ])("shows no figure (%#)", (w) => {
    show(w, WAIST);
    expect(text()).toContain("Update needed");
    expect(text()).not.toMatch(/\d|null|Falling/);
  });
  test("a server that sends no progress card", () => {
    render(<ProgressCard today="2026-12-23" />);
    expect(text()).toContain("Update needed");
  });
});

test("Today shows it last, after food", async () => {
  localStorage.setItem("ironpath.session", JSON.stringify(SESSION));
  api([200, board()]);
  const { default: TodayPage } = await import("../app/page");
  render(<TodayPage />);
  await screen.findByText("Falling about 0.6% a week");
  expect(screen.getAllByRole("region").map((r) => r.getAttribute("aria-label"))).toEqual(["Readiness", "Today's session", "Food today", "Progress"]);
  expect(screen.getByRole("link", { name: "Log sleep, energy or weight" }).getAttribute("href")).toBe("/log");
});
