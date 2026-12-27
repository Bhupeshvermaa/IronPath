// The Today screen as drawn (docs/ui-spec-canvas-2026-12-23.md and the canvas), with real data only.
import { render, screen, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import TodayPage from "../app/page";
import { FoodCard } from "../components/FoodCard";
import { ReadinessCard } from "../components/ReadinessCard";
import { TodayCard } from "../components/TodayCard";
import { saveSession } from "../lib/session";
import type { Dashboard, Today } from "../lib/types";
import { api, board, coach, food, fresh, ready, router, SESSION, today, workout } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => router, useSearchParams: () => new URLSearchParams() }));
fresh();
const text = () => document.body.textContent ?? "";
const region = (name: string) => screen.getByRole("region", { name });
const links = (at: HTMLElement) => within(at).queryAllByRole("link").map((l) => `${l.textContent} ${l.getAttribute("href")}`);
const hold = { on_hold: true, emergency_number: "112", holds: [{ value: { reason_code: "S1_CHEST_PAIN" } }] } as never;
async function open(cards: Partial<Dashboard["cards"]> = {}) {
  saveSession(SESSION);
  const spy = api([200, board(cards)], [200, workout()]);
  render(<TodayPage />);
  await screen.findByRole("region", { name: "Today's session" });
  return spy;
}

describe("the page", () => {
  test("the date is the title, and the six cards stand in their order", async () => {
    await open({ safety: hold, coach_note: coach() });
    expect(screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent)).toEqual([expect.stringMatching(/^Wednesday,? 23 December$/)]);
    expect([...document.querySelectorAll("section")].map((s) => s.getAttribute("aria-label"))).toEqual(["Safety", "Readiness", "Today's session", "Coach note", "Food today", "Progress"]);
    expect([...document.querySelectorAll(".dark")].map((s) => s.getAttribute("aria-label"))).toEqual(["Today's session"]);
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /profile/i })).toBeNull(); // no profile page yet
  });
  test("before the day is known the title is Today, and a failed load shows no date", async () => {
    saveSession(SESSION);
    api("down");
    render(<TodayPage />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Today");
    await screen.findByRole("alert");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Today");
    expect(screen.queryAllByRole("region")).toEqual([]);
  });
  test("every link goes to a page that exists, and logging is always one tap away", async () => {
    await open();
    expect(screen.getAllByRole("link").map((l) => l.getAttribute("href"))).toEqual(["/log", "/workout", "/food/log?day=2026-12-23", "/food", "/log", "/", "/food", "/workout", "/coach"]);
  });
  test("supportive mode: no figure for food or weight, and both can still be logged", async () => {
    await open({ food: { state: "supportive", meals_logged: 2 }, progress: { weight: { state: "withheld" }, waist: null } as never });
    expect(text()).not.toMatch(/kcal|protein|≈|\bkg\b|target|Progress/);
    expect(links(region("Food today"))).toEqual(["Log a meal /food/log?day=2026-12-23", "Open food /food"]);
    expect(screen.getByRole("link", { name: "Log sleep, energy or weight" })).toBeTruthy();
  });
});

describe("the dark session card", () => {
  const show = (over: Partial<Today> = {}) => {
    render(<TodayCard today={today(over)} href="/workout" raised />);
    return region("Today's session");
  };
  const green = (at: HTMLElement) => within(at).queryAllByRole("link").filter((l) => /\bgo\b|_go_/.test(l.className)).map((l) => l.textContent);
  test("a ready day: the session, the coach's size and one green button", () => {
    const card = show();
    expect(card.className).toMatch(/\bdark\b/);
    expect(within(card).getByRole("heading", { level: 2 }).textContent).toBe("Full body B");
    expect(card.textContent).toBe("Full body BCoach38 min, 5 exercisesSee the exercises");
    expect(green(card)).toEqual(["See the exercises"]);
  });
  test("no plate, and no count of sessions, until the server sends the week", () => {
    const card = show();
    expect(card.querySelector("svg, img, canvas")).toBeNull();
    expect(card.textContent).not.toMatch(/week|\d\s*(\/|of)\s*\d|done/i);
  });
  test.each<[string, Partial<Today>, string, string[]]>([
    ["open", { state: "in_progress" }, "Workout in progressCoachFull body B: 38 min, 5 exercisesSee the exercises", ["See the exercises"]],
    ["done", { state: "done" }, "Workout done for todayCoachFull body B: 38 min, 5 exercisesSee the summary", []],
    ["rest", { state: "rest_day", planned: null, notes: ["Rest well."] }, "Rest dayRest well.Open workout", []],
    ["not started", { state: "not_started", planned: null, notes: ["Start a plan."] }, "No plan started yetSet up your planOpen workout", ["Set up your plan"]],
    ["on hold", { state: "on_hold", blocked: "on_hold", planned: null, notes: ["Paused because of a symptom."] }, "Training is pausedPaused because of a symptom.Open workout", []],
    ["open, then paused", { state: "in_progress", blocked: "on_hold" }, "Workout in progressTraining is pausedSee the exercises", []],
    ["waiting for a doctor", { state: "clearance_pending", blocked: "clearance_pending", planned: null }, "Waiting for a doctor's OKHas a doctor checked you? Tell the coach.Open workout", []],
    ["no safe exercises", { state: "no_safe_exercises", blocked: "no_safe_exercises", planned: null }, "No safe exercises to suggestOpen workout", []],
  ])("%s: today's words on the same dark card; green only for what can be done now", (_, over, words, leads) => {
    const card = show(over);
    expect(card.textContent).toBe(words);
    expect(card.className).toMatch(/\bdark\b/);
    expect(green(card)).toEqual(leads);
  });
  test("an unknown state is a plain card and shows nothing of the day", () => {
    const card = show({ state: "deload_day" });
    expect(card.className).not.toMatch(/\bdark\b/);
    expect(card.textContent).toContain("Update needed");
    expect(card.textContent).not.toContain("Full body B");
  });
  test("on other pages the card stays as it was", () => {
    render(<TodayCard today={today()} />);
    expect(region("Today's session").className).not.toMatch(/\bdark\b/);
    expect(text()).toBe("Today's sessionFull body B38 min, 5 exercises");
  });
});

describe("the light cards", () => {
  test("readiness has one link to the log, and never names a colour", () => {
    render(<ReadinessCard readiness={ready({ sleep_hours: 5 }, { estimate: { value: { level: "yellow", reasons: ["SLEEP_LT_6H"] } } })} />);
    expect(screen.getAllByRole("link").map((l) => `${l.getAttribute("aria-label")} ${l.getAttribute("href")}`)).toEqual(["Edit what you told us today /log"]);
    expect(text()).not.toMatch(/\b(yellow|green|red)\b/i);
  });
  test("nothing told: the link asks for sleep, there is nothing to edit", () => {
    render(<ReadinessCard readiness={{ ...board().cards.readiness, state: "check_in" } as never} />);
    expect(links(region("Readiness"))).toEqual(["Log your sleep /log"]);
  });
  test("food: the button is on Today only, and the unknown stays unknown", () => {
    const { rerender } = render(<FoodCard food={food()} href="/food" log="/food/log?day=2026-12-23" />);
    expect(links(region("Food today"))).toEqual(["Log a meal /food/log?day=2026-12-23", "Open food /food"]);
    expect(text()).toContain("≈ 321 kcal (288 to 354)");
    rerender(<FoodCard food={food()} />);
    expect(links(region("Food today"))).toEqual([]);
    rerender(<FoodCard food={food({ state: "new" })} href="/food" log="/food/log?day=2026-12-23" />);
    expect(text()).not.toMatch(/kcal|Log a meal/);
  });
});
