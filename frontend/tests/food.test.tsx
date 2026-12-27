import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import LogPage from "../app/food/log/page";
import FoodPage from "../app/food/page";
import { readSession, saveSession } from "../lib/session";
import type { Day } from "../lib/types";
import { counted, EGG, food, found, fresh, PANEER, router, query, server, SESSION, stored } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router, query } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams(Object.entries(query).filter((q): q is [string, string] => q[1] !== null)) };
});
fresh();
beforeEach(() => void vi.useFakeTimers({ now: new Date("2026-12-23T07:35:00Z"), toFake: ["Date"] }));
afterEach(() => void vi.useRealTimers());
const SAVE = /^(Log (?!a meal)|Save changes$|Try again$)/; // its words follow the meal chosen
const text = () => document.body.textContent ?? "";
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const everything = () => document.body.innerHTML + [...document.querySelectorAll("input,textarea")].map((e) => (e as HTMLInputElement).value).join();
const puts = (spy: ReturnType<typeof server>) =>
  spy.mock.calls.filter(([, i]) => i.method === "PUT").map(([url, i]) => ({ id: url.split("/").at(-1), body: JSON.parse(i.body as string) }));

const DAY = "GET /nutrition/day", LOGS = "GET /nutrition/food-logs", FOODS = "GET /nutrition/foods", PUT = "PUT /nutrition/food-logs", DELETE = "DELETE /nutrition/food-logs";
const lunch = stored("m1", [
  { id: "i1", name: EGG.name, food_id: "egg", quantity: 1, unit: "portion", amount_is: "assumed", portion: EGG.portion },
  { id: "i2", name: "Paneer", food_id: "pan", quantity: 120, unit: "g", amount_is: "yours" },
], { notes: "at work", diet_notes: [{ kind: "allergy", food: "Paneer", text: "Paneer may not suit you: you told us milk is an allergy or intolerance." }] });
const chat = stored("m2", [], { text: "dosa at a wedding", meal_slot: "dinner" });

describe("Food", () => {
  async function open(day: unknown, meals = [lunch], more: Record<string, unknown> = {}) {
    saveSession(SESSION);
    const spy = server({ [DAY]: day, [LOGS]: { meals: meals.map((m) => m.log) }, ...more });
    render(<FoodPage />);
    await screen.findByRole("link", { name: "Log a meal" });
    return spy;
  }

  test("meals as facts, totals as estimates, guesses marked, notes quiet", async () => {
    await open(counted([lunch.meal]));
    const meal = within(screen.getByRole("article", { name: "Lunch" }));
    expect(meal.getAllByRole("listitem").map((l) => l.textContent)).toEqual([`${EGG.name}≈ 1 large egg`, "Paneer120 g"]);
    expect(meal.getByText(/Paneer may not suit you/)).toBeTruthy();
    expect(meal.queryByRole("alert")).toBeNull();
    expect(text()).toContain("Your note: at work");
    expect(text()).toContain("≈ 321 kcalLikely 288 to 354 kcal");
    expect(text()).toContain("About 1,529 kcal leftCoachToday's target: 1,850 kcal");
    expect(meal.getByRole("link", { name: "Edit" }).getAttribute("href")).toBe("/food/log?day=2026-12-23&edit=m1");
    expect(screen.queryByRole("link", { name: "Open food" })).toBeNull();
  });
  test("nothing logged", async () => {
    await open(counted([], { estimated: null, notes: ["Nothing is logged for this day yet."] }), []);
    expect(text().match(/Nothing is logged for this day yet/g)).toHaveLength(1);
    expect(text()).not.toContain("≈");
    expect(screen.queryByRole("article")).toBeNull();
  });
  test("partial: what isn't counted is listed with why", async () => {
    const f = food();
    await open(counted([lunch.meal, chat.meal], { estimated: { ...f.estimated!, partial: true }, uncounted: [{ type: "meal", ref: "m2", meal_ref: "m2", meal_slot: "dinner", name: "dosa at a wedding", why: "Told in chat, with no amounts to count." }],
      remaining: { kcal: { target: 1850, text: "Up to about 1,562 kcal left" } } }), [lunch, chat]);
    expect(screen.getByRole("list", { name: "Not counted" }).textContent).toBe("“dosa at a wedding”Dinner. Told in chat, with no amounts to count.Add amounts");
    expect(text()).toContain("Up to about 1,562 kcal left");
    expect(screen.getByRole("link", { name: "List its foods" }).getAttribute("href")).toBe("/food/log?day=2026-12-23&edit=m2");
  });
  test("nothing countable is never 0", async () => {
    await open(counted([chat.meal], { estimated: null, remaining: null, uncounted: [{ type: "meal", ref: "m2", meal_ref: "m2", meal_slot: "dinner", name: "dosa", why: "Told in chat." }] }), [chat]);
    expect(screen.getByRole("region", { name: "Eaten today" }).textContent).toBe("Eaten today");
    expect(screen.queryByRole("img")).toBeNull();
    expect(text()).not.toMatch(/kcal|\b0\b/);
  });
  test.each([
    ["calories_only", { kcal: { target: 1850, text: "About 1,529 kcal left" } }, "About 1,529 kcal left"],
    ["paused", null, "Your targets are paused."], ["not_started", null, "No food target started yet."],
  ])("%s", async (target_state, remaining, said) => {
    await open(counted([lunch.meal], { target_state, remaining, notes: ["Your targets are paused."] }));
    expect(text()).toContain(said);
    expect(text()).not.toMatch(/g of (protein|carbs|fat) left/);
    if (!remaining) expect(text()).not.toMatch(/Today's target|above/);
  });
  test("a state it doesn't know shows no figure, and still shows the meals", async () => {
    await open(counted([lunch.meal], { target_state: "fasting" }));
    expect(text()).toContain("Update needed");
    expect(text()).not.toContain("kcal");
    expect(screen.getByRole("article", { name: "Lunch" })).toBeTruthy();
  });
  test("supportive mode: no figure and no figure word, also not from the other endpoint", async () => {
    const m = stored("m1", [{ id: "i1", name: "500 kcal shake", shown: "a food the user added" }], { notes: "that was 500 calories",
      diet_notes: [{ kind: "unchecked", food: "500 kcal shake", text: "We can't check every ingredient in 500 kcal shake, so check it for milk." }] });
    await open({ date: "2026-12-23", meals: [m.meal] } satisfies Day, [m]);
    expect(text()).toContain("a food the user added");
    expect(text()).toContain("so check it for milk");
    expect(text()).toContain("You added a note.");
    expect(everything()).not.toMatch(/500|kcal|calori|protein|carbs|target|counted/i);
  });
  test("an answer with only some of its figures is not taken for supportive mode", async () => {
    saveSession(SESSION);
    server({ [DAY]: { date: "2026-12-23", meals: [], notes: [] }, [LOGS]: { meals: [] } });
    render(<FoodPage />);
    expect((await screen.findByRole("alert")).textContent).toContain("can't read the answer");
  });
  test("deleting asks once, then loads the day again", async () => {
    let gone = false;
    const spy = await open(() => (gone ? counted([], { estimated: null }) : counted([lunch.meal])), [lunch], { [DELETE]: () => { gone = true; return [204]; } });
    const first = screen.getByRole("button", { name: "Delete" });
    fireEvent.click(first);
    fireEvent.click(first);                                       // a double tap
    expect(within(screen.getByRole("group")).getAllByRole("button").map((b) => b.textContent)).toEqual(["Keep it", "Yes, delete"]);
    press("Keep it");
    press("Delete");
    expect(spy.mock.calls.some(([, i]) => i.method === "DELETE")).toBe(false);
    press("Yes, delete");
    await waitFor(() => expect(screen.queryByRole("article")).toBeNull());
    expect(spy.mock.calls.filter(([, i]) => i.method === "DELETE").map(([u]) => u.split("/").at(-1))).toEqual(["m1"]);
  });
  test("a delete that didn't go through says so and keeps the meal; one already gone is fine", async () => {
    const answers: unknown[] = ["down", [404, { detail: "Not Found" }]];
    const spy = await open(counted([lunch.meal]), [lunch], { [DELETE]: () => answers.shift() });
    const loads = () => spy.mock.calls.filter(([u]) => u.endsWith("/nutrition/day")).length;
    press("Delete");
    press("Yes, delete");
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't delete");
    press("Delete");
    expect(loads()).toBe(1);
    press("Yes, delete");
    await waitFor(() => expect(loads()).toBe(2));
    await waitFor(() => expect(screen.queryByRole("group")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("Log a meal", () => {
  const search = (path: string) => {
    const q = path.split("q=")[1];
    return found(...(q === "" ? [EGG, PANEER] : q === "anda" ? [EGG] : q.startsWith("pan") ? [PANEER] : []));
  };
  async function open(more: Record<string, unknown> = {}, edit: string | null = null) {
    saveSession(SESSION);
    query.edit = edit;
    const spy = server({ [FOODS]: search, [DAY]: counted(), [PUT]: { note_effect: null }, ...more });
    render(<LogPage />);
    await screen.findByLabelText("Find a food");
    return spy;
  }
  async function pick(q: string, name: string) {
    type("Find a food", q);
    fireEvent.click(await screen.findByRole("button", { name }));
  }
  const save = () => press(SAVE);
  const eggLunch = async () => {
    await pick("anda", EGG.name);
    fireEvent.click(screen.getByLabelText("Lunch"));
  };

  test("a Hinglish search, a guess left alone, a gram-only food changed, then back to Food", async () => {
    const spy = await open();
    expect((screen.getAllByRole("radio") as HTMLInputElement[]).some((r) => r.checked)).toBe(false);
    await eggLunch();
    expect(text()).toContain("assumed, change it if you know");
    expect((screen.getByLabelText(`Unit for ${EGG.name}`) as HTMLSelectElement).selectedOptions[0].text).toBe("× large egg");
    await pick("paneer", "Paneer");
    expect([...(screen.getByLabelText("Unit for Paneer") as HTMLSelectElement).options].map((o) => o.value)).toEqual(["g"]);
    type("Amount of Paneer", "150");
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
    const [{ id, body }] = puts(spy);
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    expect(body).toMatchObject({ meal_slot: "lunch", items: [{ food_id: "egg", quantity: 1, unit: "portion", assumed: true }, { food_id: "pan", quantity: 150, unit: "g" }] });
    expect(body.items[1]).not.toHaveProperty("assumed");
  });
  test("a food we don't have can be typed, with no amount", async () => {
    const spy = await open();
    type("Find a food", " Amma's   dosa ");
    await screen.findByText("Not in our food list.");
    press("Add “Amma's dosa” as typed");
    fireEvent.click(screen.getByLabelText("Snack"));
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalled());
    expect(puts(spy)[0].body.items).toEqual([{ name: "Amma's dosa" }]);
  });
  test("a failed search still lets a food be typed", async () => {
    await open({ [FOODS]: (path: string) => (path.endsWith("q=") ? found() : "down") });
    type("Find a food", "dosa");
    await screen.findByText("We couldn't search just now.");
    expect(screen.getByRole("button", { name: "Add “dosa” as typed" })).toBeTruthy();
  });
  test("a slow old search never replaces a newer one", async () => {
    let slow: (v: unknown) => void = () => {};
    await open({ [FOODS]: (path: string) => (path.endsWith("q=anda") ? new Promise((done) => { slow = done; }) : search(path)) });
    type("Find a food", "anda");
    await act(async () => void (await new Promise((r) => setTimeout(r, 260))));
    type("Find a food", "paneer");
    await screen.findByRole("button", { name: "Paneer" });
    await act(async () => slow(found(EGG)));
    expect(screen.queryByRole("button", { name: EGG.name })).toBeNull();
    expect(screen.getByRole("button", { name: "Paneer" })).toBeTruthy();
  });
  test("an unfinished meal is not sent, and says what is missing", async () => {
    const spy = await open();
    save();
    expect(screen.getByRole("alert").textContent).toContain("which meal");
    await eggLunch();
    type(`Amount of ${EGG.name}`, "99");
    save();
    expect(text()).toContain("At most 20.");
    expect(puts(spy)).toEqual([]);
  });
  test("no answer locks the form, and trying again sends the very same request", async () => {
    const answers: unknown[] = ["down", [502, {}], { note_effect: null }];
    const spy = await open({ [PUT]: () => answers.shift() });
    await eggLunch();
    save();
    await screen.findByRole("button", { name: "Try again" });
    expect(text()).toContain("can't be saved twice");
    expect(screen.getByLabelText("Find a food").closest("fieldset")!.disabled).toBe(true);
    save();
    await waitFor(() => expect(puts(spy)).toHaveLength(2));
    await waitFor(() => expect(screen.getByRole("button", { name: "Try again" })).toHaveProperty("disabled", false));
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
    const [a, b, c] = puts(spy);
    expect([b, c]).toEqual([a, a]);
  });
  test("two taps send one request", async () => {
    let done: (v: unknown) => void = () => {};
    const spy = await open({ [PUT]: () => new Promise((r) => { done = r; }) });
    await eggLunch();
    const form = document.querySelector("form")!;
    fireEvent.submit(form);
    fireEvent.submit(form);
    await act(async () => done({ note_effect: null }));
    expect(puts(spy)).toHaveLength(1);
  });
  test("a refusal says why in plain words, unlocks, and the next try is a new request", async () => {
    const answers: unknown[] = [[422, { detail: { code: "bad_time", message: "eaten_at is in the future." } }], [422, { detail: [{ loc: ["body"] }] }], { note_effect: null }];
    const spy = await open({ [PUT]: () => answers.shift() });
    await eggLunch();
    save();
    await waitFor(() => expect(text()).toContain("That time hasn't come yet"));
    expect(text()).not.toMatch(/eaten_at|bad_time/);
    save();
    await waitFor(() => expect(text()).toContain("Please check the foods and amounts."));
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalled());
    expect(new Set(puts(spy).map((p) => p.id)).size).toBe(3);
  });
  test("an ended sign-in goes to sign in", async () => {
    await open({ [PUT]: [401, { detail: "session expired or signed out" }] });
    await eggLunch();
    save();
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(readSession()).toBeNull();
  });
  test("a safety message stays until it is dismissed, and leads to Today", async () => {
    await open({ [PUT]: { note_effect: { level: "red", text: "Get urgent medical help.", support: null, hint: "h" } } });
    await eggLunch();
    save();
    expect((await screen.findByRole("alert")).textContent).toBe("Get urgent medical help.");
    expect(router.push).not.toHaveBeenCalled();
    press("Go to Today");
    expect(router.push).toHaveBeenCalledWith("/");
  });
  test("a support message stays too; an ordinary note says nothing", async () => {
    const answers: unknown[] = [{ note_effect: { level: "none", text: null, support: null, hint: "Notes are not read." } }, { note_effect: { level: "support", text: "Thank you for telling us.", support: "A helpline.", hint: "h" } }];
    await open({ [PUT]: () => answers.shift() });
    await eggLunch();
    save();
    await waitFor(() => expect(router.push).toHaveBeenCalledTimes(1));
    save();
    await screen.findByText("A helpline.");
    expect(text()).toContain("Thank you for telling us.");
    expect(router.push).toHaveBeenCalledTimes(1);
    press("OK");
    expect(router.push).toHaveBeenLastCalledWith("/food");
  });
  test("what is being written survives a look at another tab", async () => {
    let away = false;                                              // the connection goes while the user is elsewhere
    await open({ [FOODS]: (path: string) => (away ? "down" : search(path)) });
    await eggLunch();
    away = true;
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
    expect(screen.getByLabelText(`Amount of ${EGG.name}`)).toBeTruthy();
  });

  describe("editing", () => {
    const reads = (day: unknown, m: typeof lunch) => ({ [DAY]: day, [LOGS]: { meals: [m.log] } });

    test("a changed amount is a new meal over the old one, with its note, and the guess still a guess", async () => {
      const spy = await open(reads(counted([lunch.meal]), lunch), "m1");
      expect(screen.getByLabelText("Note (optional)")).toHaveProperty("value", "at work");
      type("Amount of Paneer", "80");
      save();
      await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food"));
      const [{ id, body }] = puts(spy);
      expect(id).not.toBe("m1");
      expect(body).toMatchObject({ replaces_id: "m1", notes: "at work", eaten_at: lunch.log.eaten_at });
      expect(body.items).toEqual([{ food_id: "egg", quantity: 1, unit: "portion", assumed: true }, { food_id: "pan", quantity: 80, unit: "g" }]);
    });
    test("supportive mode: the form shows no typed figure, and saving keeps the name and the note", async () => {
      const m = stored("m1", [{ id: "i1", name: "500 kcal shake", shown: "a food the user added" }], { notes: "that was 500 calories" });
      const spy = await open(reads({ date: "2026-12-23", meals: [m.meal] }, m), "m1");
      expect(text()).toContain("Your note is kept.");
      expect(everything()).not.toMatch(/500|kcal|calorie/i);
      save();
      await waitFor(() => expect(puts(spy)).toHaveLength(1));
      expect(puts(spy)[0].body).toMatchObject({ items: [{ name: "500 kcal shake" }], notes: "that was 500 calories" });
    });
    test("a meal told in chat gets its foods listed", async () => {
      const spy = await open(reads(counted([chat.meal]), chat), "m2");
      expect(text()).toContain("You told the coach: dosa at a wedding");
      await pick("anda", EGG.name);
      save();
      await waitFor(() => expect(puts(spy)[0].body).toMatchObject({ replaces_id: "m2", meal_slot: "dinner" }));
    });
    test("a meal changed elsewhere: before opening, and while writing", async () => {
      saveSession(SESSION);
      query.edit = "gone";
      server({ ...reads(counted([lunch.meal]), lunch), [FOODS]: search });
      const { unmount } = render(<LogPage />);
      await screen.findByText(/isn't in this day's list any more/);
      unmount();
      await open({ ...reads(counted([lunch.meal]), lunch), [PUT]: [409, { detail: { code: "replaces_gone", message: "x" } }] }, "m1");
      save();
      await waitFor(() => expect(text()).toContain("already changed or deleted"));
    });
  });
});

describe("earlier days", () => {
  const dinner = stored("d1", [{ id: "x1", name: "Paneer", food_id: "pan", quantity: 120, unit: "g", amount_is: "yours" }],
    { meal_slot: "dinner", eaten_at: "2026-12-22T15:30:00+00:00" });
  const past = (over = {}) => counted([dinner.meal], { date: "2026-12-22", target_state: "not_today", remaining: null, ...over });
  /** The server's answers for today (the 23rd) and, by date, for the others. */
  const days = (more: Record<string, unknown> = {}) => server({
    [DAY]: (path: string) => (path.includes("date=2026-12-22") ? past() : path.includes("date=") ? counted([], { date: path.split("date=")[1], target_state: "not_today", remaining: null, estimated: null }) : counted([lunch.meal])),
    [LOGS]: (path: string) => ({ meals: path.includes("2026-12-22") ? [dinner.log] : path.includes("2026-12-23") ? [lunch.log] : [] }),
    [FOODS]: found(EGG, PANEER), [PUT]: { note_effect: null }, ...more,
  });
  const link = (name: string) => screen.queryByRole("link", { name })?.getAttribute("href") ?? null;
  const show = async (day: string | null) => {
    saveSession(SESSION);
    query.day = day;
    const view = render(<FoodPage />);
    await screen.findByRole("link", { name: "Log a meal" });
    return view;
  };

  test("today leads back only, by name", async () => {
    days();
    await show(null);
    expect(screen.getByRole("navigation", { name: "Days" }).textContent).toContain("TodayWednesday, 23 December");
    expect([link("Previous day"), link("Next day")]).toEqual(["/food?day=2026-12-22", null]);
  });
  test("yesterday: its meals and total, nothing about what is left, and every link keeps the day", async () => {
    days();
    await show("2026-12-22");
    expect(text()).toContain("YesterdayTuesday, 22 December");
    expect(screen.getByRole("region", { name: "Eaten that day" }).textContent).toContain("≈ 321 kcal");
    expect(screen.getByRole("article", { name: "Dinner" }).textContent).toMatch(/9:00.pm/i);
    expect(text()).not.toMatch(/kcal left|of (protein|carbs|fat) left|Today's target|Eaten today|Update needed/);
    expect([link("Previous day"), link("Next day"), link("Log a meal"), link("Edit")]).toEqual(
      ["/food?day=2026-12-21", "/food", "/food/log?day=2026-12-22", "/food/log?day=2026-12-22&edit=d1"]);
  });
  test("the oldest day leads forward only; a day that can't be opened is today", async () => {
    const spy = days();
    const { unmount } = await show("2026-12-17");
    expect([link("Previous day"), link("Next day")]).toEqual([null, "/food?day=2026-12-18"]);
    unmount();
    for (const bad of ["2026-12-16", "2026-12-24", "nonsense"]) {
      const { unmount } = await show(bad);
      expect(text()).toContain("TodayWednesday, 23 December");
      unmount();
    }
    expect(spy.mock.calls.map(([u]) => u).join()).not.toMatch(/2026-12-16|2026-12-24|nonsense/);
  });
  test("supportive mode shows no figure on an earlier day", async () => {
    const m = stored("d1", [{ id: "x1", name: "500 kcal shake", shown: "a food the user added" }], { notes: "500 calories" });
    days({ [DAY]: (path: string) => ({ date: path.includes("date=") ? "2026-12-22" : "2026-12-23", meals: [m.meal] }), [LOGS]: { meals: [m.log] } });
    await show("2026-12-22");
    expect(screen.getByRole("region", { name: "Food that day" }).textContent).toBe("Regular meals and snacks matter most.I'm not showing any numbers for food right now.");
    expect(everything()).not.toMatch(/500|kcal|calori|protein|carbs|target/i);
  });
  test("an earlier day with a target state it doesn't know shows no figure", async () => {
    days({ [DAY]: (path: string) => (path.includes("date=") ? past({ target_state: "all" }) : counted()) });
    await show("2026-12-22");
    expect(text()).toContain("Update needed");
    expect(text()).not.toContain("kcal");
  });
  test("switching clears the old day at once, and its slow answer never comes back", async () => {
    let slow: (v: unknown) => void = () => {};
    days({ [DAY]: (path: string) => (path.includes("date=2026-12-22") ? new Promise((done) => { slow = done; }) : path.includes("date=") ? counted([], { date: "2026-12-21", target_state: "not_today", remaining: null, estimated: null }) : counted([lunch.meal])) });
    const { rerender } = await show(null);
    query.day = "2026-12-22";
    rerender(<FoodPage />);
    expect(text()).toContain("Loading");
    expect(text()).not.toContain("kcal");
    await act(async () => void (await new Promise((r) => setTimeout(r, 20))));
    query.day = "2026-12-21";
    rerender(<FoodPage />);
    await screen.findByText("Monday, 21 December");
    await act(async () => slow(past()));
    expect(text()).toContain("Monday, 21 December");
    expect(text()).not.toContain("kcal");
  });
  test("a delete answered after switching days loads the day on screen", async () => {
    let done: (v: unknown) => void = () => {};
    const spy = days({ [DELETE]: () => new Promise((r) => { done = r; }) });
    const { rerender } = await show("2026-12-22");
    press("Delete");
    press("Yes, delete");
    query.day = null;
    rerender(<FoodPage />);
    await screen.findByText("Wednesday, 23 December");
    const before = spy.mock.calls.length;
    await act(async () => done([204]));
    await waitFor(() => expect(spy.mock.calls.length).toBe(before + 3));
    expect(text()).toContain("Wednesday, 23 December");
    expect(screen.queryByRole("article", { name: "Dinner" })).toBeNull();
  });

  async function form(day: string | null, edit: string | null = null) {
    saveSession(SESSION);
    [query.day, query.edit] = [day, edit];
    render(<LogPage />);
    await screen.findByLabelText("Find a food");
  }
  async function fill() {
    type("Find a food", "anda");
    fireEvent.click(await screen.findByRole("button", { name: EGG.name }));
    fireEvent.click(screen.getByLabelText("Dinner"));
  }
  test("last night's dinner: the day is named, the time is asked, and it returns to that day", async () => {
    const spy = days();
    await form("2026-12-22");
    expect(text()).toContain("Log a mealYesterday");
    expect(link("Back")).toBe("/food?day=2026-12-22");
    await fill();
    press(SAVE);
    expect(screen.getByRole("alert").textContent).toContain("time you ate");
    type("Time you ate", "21:30");
    press(SAVE);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food?day=2026-12-22"));
    expect(puts(spy)[0].body.eaten_at).toBe("2026-12-22T16:00:00.000Z");
  });
  test("today's form fills in the time now, on the profile's clock and not the device's", async () => {
    days({ "GET /me": { timezone: "America/New_York" } });
    await form("2026-12-23");
    expect(screen.getByLabelText("Time you ate")).toHaveProperty("value", "02:35");
  });
  test("a form left open past midnight keeps its day and returns to it", async () => {
    const spy = days();
    await form("2026-12-23");
    await fill();
    vi.setSystemTime(new Date("2026-12-23T18:40:00Z")); // 00:10 on the 24th in India
    press(SAVE);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food?day=2026-12-23"));
    expect(puts(spy)[0].body.eaten_at).toBe("2026-12-23T07:35:00.000Z");
  });
  test("editing an earlier meal reads that day, and the meal stays on it", async () => {
    const spy = days();
    await form("2026-12-22", "d1");
    expect(screen.getByLabelText("Time you ate")).toHaveProperty("value", "21:00");
    type("Amount of Paneer", "80");
    press(SAVE);
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/food?day=2026-12-22"));
    expect(puts(spy)[0].body).toMatchObject({ replaces_id: "d1", eaten_at: dinner.log.eaten_at });
  });
  test("a support message on an earlier day leads back to that day", async () => {
    days({ [PUT]: { note_effect: { level: "support", text: "Thank you for telling us.", support: null, hint: "h" } } });
    await form("2026-12-22");
    await fill();
    type("Time you ate", "21:30");
    press(SAVE);
    await screen.findByText("Thank you for telling us.");
    press("OK");
    expect(router.push).toHaveBeenLastCalledWith("/food?day=2026-12-22");
  });
  test("a profile timezone it can't read is an answer it can't read", async () => {
    days({ "GET /me": { timezone: "Mars/Base" } });
    saveSession(SESSION);
    render(<FoodPage />);
    expect((await screen.findByRole("alert")).textContent).toContain("can't read the answer");
  });
});
