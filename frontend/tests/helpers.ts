import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import type { CountedFood, Dashboard, Today } from "../lib/types";

export const SESSION = { token: "tok-1", expires_at: "2999-01-01T00:00:00Z" };
export const router = { replace: vi.fn() };

export function fresh() {
  beforeEach(() => {
    localStorage.clear();
    router.replace.mockReset();
  });
  afterEach(cleanup);
}

/** Answers each request in turn: [status, body], or "down" for no answer. Returns the fetch spy. */
export function api(...answers: ([number, unknown?] | "down")[]) {
  const spy = vi.fn(async (_url: string, _init: RequestInit) => {
    const next = answers.shift();
    if (!next) throw new Error("an unexpected request");
    if (next === "down") throw new TypeError("Failed to fetch");
    return new Response(next[0] === 204 ? null : JSON.stringify(next[1] ?? {}), { status: next[0] });
  });
  vi.stubGlobal("fetch", spy);
  return spy;
}

export const today = (over: Partial<Today> = {}): Today => ({
  state: "ready", blocked: null, notes: [], open_session: null,
  planned: { ref: "p", name: "Full body B", est_minutes: 38, exercise_count: 5 }, ...over,
});

const r = (value: number, low: number, high: number) => ({ value, low, high });
export const food = (over: Partial<CountedFood> = {}): CountedFood => ({
  state: "logged", meals_logged: 1, uncounted_count: 0, target_state: "all", notes: [],
  estimated: { partial: false, kcal: r(321, 288, 354), protein_g: r(21, 19, 24), carbs_g: r(4, 3, 4), fat_g: r(25, 22, 28) },
  remaining: {
    kcal: { target: 1850, text: "About 1,529 kcal left" }, protein_g: { target: 85, text: "About 64 g of protein left" },
    carbs_g: { target: 265, text: "About 261 g of carbs left" }, fat_g: { target: 50, text: "About 25 g of fat left" },
  },
  ...over,
});

export const board = (cards: Partial<Dashboard["cards"]> = {}): Dashboard => ({
  local_date: "2026-12-23", cards: { safety: null, today: today(), food: food(), ...cards },
});
