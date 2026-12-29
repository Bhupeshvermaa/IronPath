import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import CoachPage from "../app/coach/page";
import LogPage from "../app/food/log/page";
import FoodPage from "../app/food/page";
import SavedPage from "../app/food/saved/page";
import TodayPage from "../app/page";
import { keepMessage } from "../lib/chat";
import { saveSession } from "../lib/session";
import { stopSync } from "../lib/queue";
import type { Dashboard } from "../lib/types";
import { board, counted, EGG, found, fresh, query, router, server, SESSION, today, workout } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router, query } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams(Object.entries(query).filter((q): q is [string, string] => q[1] !== null)) };
});
const asks = query as typeof query & { ask?: string | null };
fresh();
beforeEach(() => {
  asks.ask = null;
  vi.useFakeTimers({ now: new Date("2026-12-23T07:40:00Z"), toFake: ["Date"] });
  saveSession(SESSION);
});
afterEach(() => { cleanup(); stopSync(); vi.useRealTimers(); });

const HEALTH = "Something wrong with your health? Tell the coach";
const LIFT = { confirm_id: "c1", kind: "lift_hold", summary: "Lift the safety hold? Confirm only if a doctor has checked this." };
const HOLD = { emergency_number: "112", holds: [{ ref: "h", value: { pattern: null, reason_code: "S1_CHEST_PAIN" } }] };
const text = () => document.body.textContent ?? "";
const first = () => screen.queryByRole("region", { name: "Finish setting up first" });
const box = () => screen.queryByLabelText("Message the coach", { selector: "textarea" }) as HTMLTextAreaElement | null;
const loaded = () => waitFor(() => expect(text()).not.toContain("Loading"));
const who = (setup_done?: unknown) => ({ user_id: "u1", timezone: "Asia/Kolkata", ...(setup_done !== undefined && { setup_done }) });

describe("Food", () => {
  const PAGES: [string, () => React.ReactNode, Partial<typeof query>][] = [
    ["Food", FoodPage, {}], ["an earlier day", FoodPage, { day: "2026-12-21" }], ["the meal form", LogPage, {}], ["a meal being edited", LogPage, { edit: "m1" }],
    ["a saved meal being logged", LogPage, { saved: "s1" }], ["Saved meals", SavedPage, {}], ["a saved meal being edited", SavedPage, { edit: "s1" }]];
  async function open(Page: () => React.ReactNode, at: Partial<typeof query>, setup_done?: unknown) {
    Object.assign(query, at);
    server({ "GET /me": who(setup_done), "GET /nutrition/day": counted(), "GET /nutrition/food-logs": { meals: [] }, "GET /nutrition/saved-meals": { saved_meals: [] }, "GET /nutrition/foods": found(EGG) });
    render(<Page />);
    await loaded();
  }
  test.each(PAGES)("%s waits until setup is done, and says what to do", async (_name, Page, at) => {
    await open(Page, at, false);
    expect(first()!.textContent).toBe("Finish setting up firstFood opens once all five steps are answered.Set up your plan");
    expect(screen.getByRole("link", { name: "Set up your plan" }).getAttribute("href")).toBe("/setup");
    expect(document.querySelector("form, article")).toBeNull();
    expect(text()).not.toMatch(/kcal|protein|Copy|isn't in/);
    expect(screen.queryByRole("link", { name: "Log a meal" })).toBeNull();
  });
  test.each(PAGES)("%s opens when it is done, and when the server doesn't say", async (_name, Page, at) => {
    for (const say of [true, undefined, null, "no"]) {
      await open(Page, at, say);
      expect(first()).toBeNull();
      cleanup();
    }
  });
});

describe("Today", () => {
  async function open(over: Partial<Dashboard>, cards: Partial<Dashboard["cards"]> = {}) {
    server({ "GET /dashboard": { ...board(cards), ...over }, "GET /workouts/today": workout() });
    render(<TodayPage />);
    await screen.findByRole("region", { name: "Today's session" });
  }
  test("no food card before setup is done, and the way to setup", async () => {
    await open({ setup_done: false }, { today: today({ state: "not_started", planned: null }) });
    expect(screen.queryByRole("region", { name: "Food today" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Log a meal" })).toBeNull();
    expect(screen.getByRole("link", { name: "Set up your plan" }).getAttribute("href")).toBe("/setup");
    expect(screen.getByRole("link", { name: "Log sleep, energy or weight" })).toBeTruthy();
  });
  test.each([[true], [undefined]])("the food card with setup_done %s", async (setup_done) => {
    await open({ setup_done });
    expect(screen.getByRole("region", { name: "Food today" })).toBeTruthy();
  });
});

describe("Coach", () => {
  async function open(over: { cards?: Partial<Dashboard["cards"]>; confirm?: unknown[]; setup_done?: boolean } = {}) {
    const s = { board: { ...board({ today: today({ state: "not_started", planned: null }), ...over.cards }), setup_done: "setup_done" in over ? over.setup_done : false }, confirm: over.confirm ?? [], down: false };
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      const path = `${init.method ?? "GET"} ${url.split("/api/v1")[1]}`;
      if (s.down) throw new TypeError("Failed to fetch");
      if (path.startsWith("POST /confirmations/")) {
        s.confirm = [];
        s.board = { ...s.board, cards: { ...s.board.cards, safety: null, today: today({ state: "not_started", planned: null }) } };
        return new Response("{}");
      }
      if (path.startsWith("GET /coach/history")) return new Response(JSON.stringify({ timezone: "Asia/Kolkata", messages: [], next_before: null }));
      if (path === "GET /confirmations") return new Response(JSON.stringify({ confirmations: s.confirm }));
      if (path === "GET /dashboard") return new Response(JSON.stringify(s.board));
      throw new Error(`an unexpected request: ${path}`);
    }));
    render(<CoachPage />);
    await loaded();
    return s;
  }
  /** Coming back to the tab loads the page again. */
  const back = async () => {
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    await loaded();
  };

  test("waits until setup is done, with one tap to the chat for a health problem", async () => {
    await open();
    expect(first()!.textContent).toBe(`Finish setting up firstCoach opens once all five steps are answered.Set up your plan${HEALTH}`);
    expect(box()).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: HEALTH }));
    expect(first()).toBeNull();
    expect(document.activeElement).toBe(box());
    await back();
    expect(box()).toBeTruthy(); // it stays until the page is left
  });
  test.each([[true], [undefined]])("opens with setup_done %s, and takes no focus", async (setup_done) => {
    await open({ setup_done });
    expect(box()).toBeTruthy();
    expect(first()).toBeNull();
    expect(document.activeElement).toBe(document.body);
  });
  test.each(["on_hold", "clearance_pending", "pregnancy", "no_safe_exercises", "a_new_pause"])("never waits while training is paused: %s", async (blocked) => {
    await open({ cards: { today: today({ state: blocked, blocked, planned: null }) } });
    expect(box()).toBeTruthy();
    expect(first()).toBeNull();
  });
  test("never waits during a hold, and stays after it is lifted", async () => {
    await open({ cards: { safety: HOLD, today: today({ state: "on_hold", blocked: "on_hold", planned: null }) }, confirm: [LIFT] });
    expect(text()).toContain("Training and cardio are paused");
    fireEvent.click(screen.getByRole("button", { name: /^Confirm/ }));
    await waitFor(() => expect(text()).not.toContain("Training and cardio are paused"));
    expect(text()).toContain("Saved.");
    expect(box()).toBeTruthy();
  });
  test("never waits with only the safety card, or only a card to confirm", async () => {
    await open({ cards: { safety: HOLD } });
    expect(box()).toBeTruthy();
    cleanup();
    await open({ confirm: [LIFT] });
    expect(box()).toBeTruthy();
    expect(text()).toContain(LIFT.summary);
  });
  test("never waits with a message that has no reply yet", async () => {
    keepMessage({ text: "my chest hurts", key: "k1" });
    await open();
    expect(text()).toContain("my chest hurts");
    expect(screen.getByRole("button", { name: "Send again" })).toBeTruthy();
  });
  test("never waits for someone a text sent here", async () => {
    asks.ask = "1";
    await open();
    expect(box()).toBeTruthy();
    expect(first()).toBeNull();
  });
  test("no answer from the server never closes it, also not once there is one", async () => {
    const s = { go: false };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (!s.go) throw new TypeError("Failed to fetch");
      return new Response(JSON.stringify(url.endsWith("/dashboard") ? { ...board(), setup_done: false } : { confirmations: [], ...{ timezone: "Asia/Kolkata", messages: [], next_before: null } }));
    }));
    render(<CoachPage />);
    await screen.findByRole("alert");
    expect(box()).toBeTruthy();
    s.go = true;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(box()).toBeTruthy();
  });
  test("a box already being written in is never taken away by a slow answer", async () => {
    let answer = () => {};
    const wait = new Promise<void>((r) => { answer = r; });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      await wait;
      return new Response(JSON.stringify(url.endsWith("/dashboard") ? { ...board(), setup_done: false } : { confirmations: [], ...{ timezone: "Asia/Kolkata", messages: [], next_before: null } }));
    }));
    render(<CoachPage />);
    act(() => box()!.focus());
    fireEvent.change(box()!, { target: { value: "sharp pain" } });
    answer();
    await loaded();
    expect(box()!.value).toBe("sharp pain");
  });
  test("a pause that comes while the page waits opens it", async () => {
    const s = await open();
    expect(first()).toBeTruthy();
    s.board = { ...s.board, cards: { ...s.board.cards, today: today({ state: "on_hold", blocked: "on_hold", planned: null }) } };
    await back();
    expect(box()).toBeTruthy();
  });
});
