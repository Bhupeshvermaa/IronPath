import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import FoodPage from "../app/food/page";
import { readSession, saveSession } from "../lib/session";
import type { CopiedMeal } from "../lib/types";
import { counted, EGG, fresh, query, router, server, SESSION, stored } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router, query } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams(Object.entries(query).filter((q): q is [string, string] => q[1] !== null)) };
});
fresh();
beforeEach(() => void vi.useFakeTimers({ now: new Date("2026-12-23T13:10:00Z"), toFake: ["Date"] })); // 6:40 pm in India
afterEach(() => void vi.useRealTimers());

const DAY = "GET /nutrition/day", LOGS = "GET /nutrition/food-logs", COPY = "POST /nutrition/food-logs/copy";
const text = () => document.body.textContent ?? "";
const button = (name: string | RegExp) => screen.queryByRole("button", { name }) as HTMLButtonElement | null;
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const banner = () => screen.findByRole("region", { name: "Copied" });
const sent = (spy: ReturnType<typeof server>) => spy.mock.calls.filter(([, i]) => i.method === "POST").map(([, i]) => JSON.parse(i.body as string));
const refuse = (status: number, code: string, more = {}) => [status, { detail: { code, message: "raw server text", ...more } }];

const made = stored("c1", [
  { id: "i1", name: EGG.name, food_id: "egg", quantity: 1, unit: "portion", amount_is: "assumed", portion: EGG.portion },
  { id: "i2", name: "Paneer", food_id: "pan", quantity: 120, unit: "g", amount_is: "yours" },
], { meal_slot: "dinner", eaten_at: "2026-12-23T13:10:00+00:00", diet_notes: [{ kind: "allergy", food: "Paneer", text: "Paneer may not suit you: you told us milk is an allergy or intolerance." }] });
const copied = (over: Partial<CopiedMeal> = {}): CopiedMeal => ({ ...made.log, note_effect: null, copied_from_date: "2026-12-21", not_copied: [], ...over });
const effect = (level: string, over = {}) => ({ level, text: null, support: null, hint: null, ...over });

/** The Food page with an empty day; once a copy is answered, the day holds it. */
async function open(answer: unknown = copied(), more: Record<string, unknown> = {}) {
  saveSession(SESSION);
  let saved = false;
  const spy = server({
    [DAY]: (path: string) => counted(saved && !path.includes("date=2026-12-22") ? [made.meal] : [], path.includes("date=2026-12-22") ? { date: "2026-12-22", target_state: "not_today", remaining: null } : {}),
    [LOGS]: () => ({ meals: saved ? [made.log] : [] }),
    [COPY]: async (path: string) => {
      const got = typeof answer === "function" ? await answer(path) : answer;
      if (got !== "down" && !Array.isArray(got)) saved = true;
      return got;
    }, ...more,
  });
  const view = render(<FoodPage />);
  await screen.findByRole("link", { name: "Log a meal" });
  return { spy, ...view };
}
const choose = (name = "Dinner") => {
  if (button("Copy last meal")) press("Copy last meal");
  fireEvent.click(screen.getByRole("radio", { name }));
};
const copyDinner = () => {
  choose();
  press("Copy last dinner now");
};

describe("choosing", () => {
  test("no meal is chosen for the user, and it says that it saves at once", async () => {
    const { spy } = await open();
    press("Copy last meal");
    expect((screen.getAllByRole("radio") as HTMLInputElement[]).map((r) => r.checked)).toEqual(Array(6).fill(false));
    expect(text()).toContain("This saves right away, with the time now.");
    press("Copy now");
    expect(screen.getByRole("alert").textContent).toBe("Choose which meal to copy.");
    expect(sent(spy)).toEqual([]);
    choose("Pre-workout");
    expect(button("Copy last pre-workout meal now")).toBeTruthy();
    press("Cancel");
    press("Copy last meal");
    expect((screen.getAllByRole("radio") as HTMLInputElement[]).some((r) => r.checked)).toBe(false);
  });
  test("an earlier day offers no copying", async () => {
    query.day = "2026-12-22";
    await open();
    expect(text()).toContain("Yesterday");
    expect(button("Copy last meal")).toBeNull();
  });
  test("a second dinner is said before the tap", async () => {
    await open(copied(), { [DAY]: counted([made.meal]), [LOGS]: { meals: [made.log] } });
    choose("Lunch");
    expect(text()).not.toContain("This adds another");
    choose();
    expect(text()).toContain("You've already logged dinner today. This adds another.");
  });
});

describe("a copy", () => {
  test("names its day, keeps ≈, shows today's diet notes and leads to editing it", async () => {
    const { spy } = await open();
    copyDinner();
    const box = within(await banner());
    expect(box.getByRole("heading").textContent).toBe("Copied from your dinner on Monday, 21 December");
    expect(text()).toContain("Amounts we assumed then are still marked ≈ until you change them.");
    expect(text()).toMatch(/Saved at 6:40.pm\. Notes aren't copied\./i);
    expect(text()).not.toContain("Not copied, because");
    expect(box.getByRole("link", { name: "Edit" }).getAttribute("href")).toBe("/food/log?day=2026-12-23&edit=c1");
    expect(document.activeElement).toBe(await banner());
    const meal = within(await screen.findByRole("article", { name: "Dinner" }));
    expect(meal.getAllByRole("listitem").map((l) => l.textContent)).toEqual([`${EGG.name}≈ 1 large egg`, "Paneer120 g"]);
    expect(meal.getByText(/Paneer may not suit you/)).toBeTruthy();
    const [body] = sent(spy);
    expect(Object.keys(body).sort()).toEqual(["eaten_at", "id", "idempotency_key", "meal_slot"]);
    expect(body).toMatchObject({ meal_slot: "dinner", eaten_at: "2026-12-23T13:10:00.000Z" });
    expect(body.id).toMatch(/^[0-9a-f-]{36}$/);
    press("OK");
    expect(screen.queryByRole("region", { name: "Copied" })).toBeNull();
    expect(button("Copy last meal")).toBeTruthy();
  });
  test("no line about assumed amounts when there are none", async () => {
    await open(copied({ items: [made.log.items[1]] }));
    copyDinner();
    await banner();
    expect(text()).not.toContain("Amounts we assumed");
  });
  test("meals told only in chat are named as not copied", async () => {
    await open(copied({ not_copied: [{ ref: "x", text: "two rotis" }, { ref: "y", text: null }] }));
    copyDinner();
    expect((await banner()).textContent).toContain("Not copied, because they were only told to the coach in chat:two rotisA meal");
  });
  test("the message stays on another day and when the day can't be loaded", async () => {
    let down = false;
    const { rerender } = await open(() => { down = true; return copied(); }, { [DAY]: () => (down ? "down" : counted()) });
    copyDinner();
    await screen.findByText(/couldn't reach Iron Path/);
    query.day = "2026-12-22";
    rerender(<FoodPage />);
    const box = within(await banner());
    expect(box.getByRole("link", { name: "Edit" }).getAttribute("href")).toBe("/food/log?day=2026-12-23&edit=c1");
  });
});

describe("retries", () => {
  test("no answer: the choice is gone, and trying again sends the same request, also after midnight", async () => {
    const answers: unknown[] = ["down", [502, {}], copied()];
    const { spy } = await open(() => answers.shift());
    copyDinner();
    await screen.findByText(/may or may not be copied. Try again: it can't be copied twice/);
    expect(button(/Copy last/)).toBeNull();
    vi.setSystemTime(new Date("2026-12-23T18:40:00Z"));
    press("Try again");
    await waitFor(() => expect(sent(spy)).toHaveLength(2));
    await waitFor(() => expect(button("Try again")?.disabled).toBe(false));
    press("Try again");
    await banner();
    const [a, b, c] = sent(spy);
    expect([b, c]).toEqual([a, a]);
    expect(screen.queryByRole("region", { name: "Copying" })).toBeNull();
  });
  test("two taps send one request", async () => {
    let done: (v: unknown) => void = () => {};
    const { spy } = await open(() => new Promise((r) => { done = r; }));
    choose();
    const tap = button("Copy last dinner now")!;
    act(() => { tap.click(); tap.click(); });
    await act(async () => done(copied()));
    await banner();
    expect(sent(spy)).toHaveLength(1);
  });
  test("two taps on Try again send one more request", async () => {
    let done: (v: unknown) => void = () => {};
    const answers: unknown[] = ["down", new Promise((r) => { done = r; })];
    const { spy } = await open(() => answers.shift());
    copyDinner();
    await screen.findByText(/may or may not be copied/);
    const tap = button("Try again")!;
    act(() => { tap.click(); tap.click(); });
    await act(async () => done(copied()));
    await banner();
    expect(sent(spy)).toHaveLength(2);
  });
  test("a page left open past midnight sends nothing, loads the new day and asks again", async () => {
    const { spy } = await open();
    choose();
    vi.setSystemTime(new Date("2026-12-23T18:40:00Z"));
    const before = spy.mock.calls.length;
    press("Copy last dinner now");
    expect(text()).toContain("nothing was copied");
    expect((screen.getAllByRole("radio") as HTMLInputElement[]).some((r) => r.checked)).toBe(false);
    await waitFor(() => expect(spy.mock.calls.length).toBeGreaterThan(before));
    expect(sent(spy)).toEqual([]);
  });
  test("another sign-in in this browser never sees or resends the copy", async () => {
    const { spy } = await open("down");
    copyDinner();
    await screen.findByText(/may or may not be copied/);
    saveSession({ ...SESSION, token: "tok-2" });
    await act(async () => void window.dispatchEvent(new StorageEvent("storage", { key: "ironpath.session" })));
    expect(button("Try again")).toBeNull();
    expect(sent(spy)).toHaveLength(1);
  });
  test("an answer for someone who has since signed out is not shown", async () => {
    let done: (v: unknown) => void = () => {};
    await open(() => new Promise((r) => { done = r; }));
    copyDinner();
    await act(async () => void window.dispatchEvent(new StorageEvent("storage", { key: "ironpath.session" })));
    await act(async () => done(copied()));
    expect(screen.queryByRole("region", { name: "Copied" })).toBeNull();
  });
});

describe("refusals", () => {
  test.each([
    [refuse(404, "nothing_to_copy"), "There's no earlier dinner to copy yet."],
    [refuse(409, "too_many_foods", { copied_from_date: "2026-12-21" }), "Your last dinner on Monday, 21 December has too many foods to copy as one meal."],
    [refuse(409, "id_conflict"), "Check whether it's already in your list."],
    [refuse(422, "bad_time"), "Check your device's clock."],
    [refuse(503, "notes_unavailable"), "This can't be copied right now."],
    [[422, { detail: [{ loc: ["body"] }] }], "This dinner couldn't be copied."],
  ])("%j", async (answer, said) => {
    await open(answer);
    copyDinner();
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain(said));
    expect(text()).not.toMatch(/raw server text|nothing_to_copy|Invalid/);
    expect(screen.queryByRole("region", { name: "Copied" })).toBeNull();
    expect(button("Try again")).toBeNull();
  });
  test("a dinner told only in chat: its day and words, one request, and no older day instead", async () => {
    const { spy } = await open(refuse(409, "only_told_in_chat", { copied_from_date: "2026-12-21", texts: ["dal chawal", "a sweet"] }));
    copyDinner();
    await screen.findByRole("alert");
    expect(screen.getByRole("alert").textContent).toBe("Your last dinner on Monday, 21 December was told to the coach in chat, so it has no list of foods to copy. " +
      "Log it here once and you can copy it next time.You told the coach: dal chawalYou told the coach: a sweet");
    expect(sent(spy)).toHaveLength(1);
  });
  test("the next try after a refusal is a new request; choosing again clears the words", async () => {
    const answers: unknown[] = [refuse(404, "nothing_to_copy"), copied({ meal_slot: "lunch" })];
    const { spy } = await open(() => answers.shift());
    copyDinner();
    await screen.findByRole("alert");
    choose("Lunch");
    expect(screen.queryByRole("alert")).toBeNull();
    press("Copy last lunch now");
    await banner();
    const [a, b] = sent(spy);
    expect([a.id === b.id, a.idempotency_key === b.idempotency_key]).toEqual([false, false]);
  });
  test("an ended sign-in goes to sign in", async () => {
    await open([401, { detail: "session expired or signed out" }]);
    copyDinner();
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(readSession()).toBeNull();
  });
});

describe("safety messages", () => {
  test("a hold stays until dismissed and leads to Today", async () => {
    await open(copied({ note_effect: effect("red", { text: "Get urgent medical help." }) }));
    copyDinner();
    expect(within(await banner()).getByRole("alert").textContent).toBe("Get urgent medical help.");
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    expect(text()).toContain("Get urgent medical help.");
    press("Go to Today");
    expect(router.push).toHaveBeenCalledWith("/");
  });
  test("a pointer to the coach is shown", async () => {
    await open(copied({ note_effect: effect("none", { hint: "Ask the coach about this product." }) }));
    copyDinner();
    expect((await banner()).textContent).toContain("Ask the coach about this product.");
  });
  test("supportive mode turned on by the copy: figures go before the day has loaded again, and none come back", async () => {
    let load: (v: unknown) => void = () => {};
    let on = false;
    const shake = stored("c1", [{ id: "i1", name: "a food the user added", shown: "a food the user added" }], { meal_slot: "dinner", eaten_at: made.log.eaten_at });
    await open(() => { on = true; return { ...copied(shake.log), note_effect: effect("support", { text: "Thank you for telling me.", support: "A helpline." }), not_copied: [{ ref: "x", text: "a 900 kcal thali" }] }; },
      { [DAY]: () => (on ? new Promise((r) => { load = r; }) : counted()), [LOGS]: () => ({ meals: on ? [shake.log] : [] }) });
    expect(text()).toContain("kcal");
    copyDinner();
    await banner();
    expect(text()).toContain("Loading");
    expect(text()).not.toMatch(/kcal|900|protein|target counted/i);
    await act(async () => load({ date: "2026-12-23", meals: [shake.meal] }));
    await screen.findByRole("article", { name: "Dinner" });
    expect(text()).toContain("A helpline.");
    expect(text()).toContain("told to the coach in chat:1 meal");
    expect(text()).not.toMatch(/kcal|900|protein|carbs|coach target/i);
  });
});
