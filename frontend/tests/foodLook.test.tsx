// The Food screen as drawn (docs/ui-spec-canvas-2026-12-23.md, section 4, and the canvas), with the server's own figures.
import { render, screen, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { describe, expect, test, vi } from "vitest";
import FoodPage from "../app/food/page";
import { Eaten } from "../components/Eaten";
import { FoodCard } from "../components/FoodCard";
import { MealItemCard } from "../components/MealList";
import { RangeBar } from "../components/RangeBar";
import { saveSession } from "../lib/session";
import type { CountedDay, Day } from "../lib/types";
import { counted, EGG, food, fresh, query, server, SESSION, stored } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router, query } = await import("./helpers");
  return { useRouter: () => router, useSearchParams: () => new URLSearchParams(Object.entries(query).filter((q): q is [string, string] => q[1] !== null)) };
});
fresh();
const text = () => document.body.textContent ?? "";
const region = (name: string) => screen.getByRole("region", { name });
const bar = () => screen.queryByRole("img");
const part = (name: string) => bar()!.querySelector<HTMLElement>(`[class*=${name}]`);
const place = (name: string) => parseFloat(part(name)!.style.left);
const EST = food().estimated!;
const show = (over: Partial<CountedDay> = {}, past = false) => render(<Eaten day={counted([], over)} past={past} />);

describe("the total", () => {
  test("the figure, its range, three tiles, and what is left with one Coach tag", () => {
    show();
    expect(region("Eaten today").textContent).toBe("Eaten today≈ 321 kcalLikely 288 to 354 kcal≈ 21 gprotein19 to 24 g≈ 4 gcarbs3 to 4 g≈ 25 gfat22 to 28 g" +
      "About 1,529 kcal leftCoachToday's target: 1,850 kcalAbout 64 g of protein leftAbout 261 g of carbs leftAbout 25 g of fat left");
    expect(screen.getAllByText("Coach")).toHaveLength(1);
    expect(screen.getByText("≈ 321").className).toMatch(/estimate/);
  });
  test("the user's own target: no tag, and no word of the coach, also for a screen reader", () => {
    show({ remaining: { ...food().remaining, set_by: "user" } });
    expect(region("Eaten today").textContent).toContain("About 1,529 kcal leftYour own target: 1,850 kcalAbout 64 g of protein left");
    expect(within(screen.getByRole("list", { name: "Left of your own target for today" })).getAllByRole("listitem")).toHaveLength(4);
    expect(document.body.innerHTML).not.toMatch(/coach/i);
  });
  test.each([undefined, "dietitian"])("set by %s: nobody is credited", (set_by) => {
    show({ remaining: { ...food().remaining, set_by } });
    expect(text()).toContain("About 1,529 kcal leftToday's target: 1,850 kcal");
    expect(screen.getByRole("list", { name: "Left of today's target" })).toBeTruthy();
    expect(document.body.innerHTML).not.toMatch(/coach|own/i);
  });
  test("partial: so far, plus what isn't counted, and a dashed end", () => {
    show({ estimated: { ...EST, partial: true } });
    expect(text()).toContain("≈ 321 kcalso farLikely 288 to 354 kcal, plus what isn't counted");
    expect(part("more")).toBeTruthy();
    expect(bar()!.getAttribute("aria-label")).toContain("plus what isn't counted");
  });
  test("above the target: the server's words, in the usual colour", () => {
    show({ remaining: { kcal: { target: 200, text: "About 150 kcal above today's target" } } });
    expect(screen.getByText("About 150 kcal above today's target").parentElement!.className).toMatch(/first/);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(bar()!.getAttribute("aria-label")).toBe("Likely 288 to 354 kcal eaten, against a target of 200 kcal"); // the target sent, whatever it is
    expect(text()).toContain("Today's target: 200 kcal");
  });
  test("a medical limit: only calories left, and what was eaten still shows", () => {
    show({ target_state: "calories_only", remaining: { set_by: "coach", kcal: { target: 1850, text: "About 1,529 kcal left" } }, notes: ["Check this with your doctor."] });
    expect(within(screen.getByRole("list", { name: "Left of today's coach target" })).getAllByRole("listitem")).toHaveLength(1);
    expect(text()).toContain("≈ 21 gprotein");
    expect(text()).toContain("Check this with your doctor.");
  });
  test.each<[string, boolean, string]>([
    ["paused", false, "Your food targets are paused."], ["not_started", false, "No food target started yet."], ["not_today", true, "What's left of your target shows for today only."],
  ])("%s: the total with no bar, no target and one sentence", (target_state, past, said) => {
    show({ target_state, remaining: null }, past);
    expect(text()).toContain("≈ 321 kcalLikely 288 to 354 kcal");
    expect(text()).toContain(said);
    expect(bar()).toBeNull();
    expect(text()).not.toMatch(/Coach|Today's target/);
  });
  test("nothing countable: no figure and no bar, only the server's note", () => {
    show({ estimated: null, remaining: null, notes: ["What you logged can't be counted yet, so there is no total for this day."] });
    expect(region("Eaten today").textContent).toBe("Eaten todayWhat you logged can't be counted yet, so there is no total for this day.");
    expect(bar()).toBeNull();
  });
  test("supportive mode: the two sentences, also when figures are sent by mistake", () => {
    render(<Eaten day={{ date: "2026-12-23", meals: [], remaining: food().remaining } as Day} past={false} />);
    expect(text()).toBe("Regular meals and snacks matter most.I'm not showing any numbers for food right now.");
  });
  test.each([["fasting", false], ["not_today", false], ["all", true]] as const)("a state that can't be there (%s) shows no figure", (target_state, past) => {
    show({ target_state }, past);
    expect(text()).toContain("Update needed");
    expect(text()).not.toMatch(/kcal|≈/);
  });
});

describe("the range bar", () => {
  const draw = (low: number, value: number, high: number, partial = false) => render(<RangeBar kcal={{ low, value, high }} target={1000} partial={partial} />);
  test("low, figure, high and target stand in their places on a scale of 135% of the target", () => {
    draw(270, 540, 675);
    expect([place("band"), place("mark"), parseFloat(part("band")!.style.width)].map(Math.round)).toEqual([20, 40, 30]);
    expect(place("tick")).toBeCloseTo(100 / 1.35);
    expect(part("more")).toBeNull();
    expect(bar()!.getAttribute("aria-label")).toBe("Likely 270 to 675 kcal eaten, against a target of 1,000 kcal");
  });
  test("a very high day fits whole: the scale widens, nothing is cut off", () => {
    draw(1500, 2000, 2500);
    expect(place("band") + parseFloat(part("band")!.style.width)).toBeCloseTo(100);
    expect(place("mark")).toBeCloseTo(80);
    expect(place("tick")).toBeCloseTo(40);
  });
  test("what isn't counted keeps its own room at the end", () => {
    draw(1500, 2000, 2500, true);
    expect(place("more")).toBeCloseTo(100);
    expect(bar()!.firstElementChild!.className).toMatch(/room/);
    const css = readFileSync("components/RangeBar.module.css", "utf8");
    expect(css).toMatch(/\.room \{ right: 44px/);
    expect(css).toMatch(/\.more \{ width: 44px/);
  });
  test("Today has the same bar, and none without a target or a figure", () => {
    const { rerender } = render(<FoodCard food={food()} />);
    const here = bar()!.outerHTML;
    rerender(<Eaten day={counted()} past={false} />);
    expect(bar()!.outerHTML).toBe(here);
    for (const f of [food({ target_state: "paused", remaining: null }), food({ estimated: null, remaining: null }), { state: "supportive", meals_logged: 1 } as const]) {
      rerender(<FoodCard food={f} />);
      expect(bar()).toBeNull();
    }
  });
});

describe("the page", () => {
  const lunch = stored("m1", [
    { id: "i1", name: EGG.name, food_id: "egg", quantity: 1, unit: "portion", amount_is: "assumed", portion: EGG.portion },
    { id: "i2", name: "Paneer", food_id: "pan", quantity: 120, unit: "g", amount_is: "yours" },
    { id: "i3", name: "Mixed veg sabzi", quantity: 1, unit: "bowl", amount_is: "yours" }, { id: "i4", name: "Dal", food_id: "dal" },
  ]);
  const chat = stored("m2", [], { text: "had poha", meal_slot: "breakfast" });
  const missing = [
    { type: "meal", ref: "m2", meal_ref: "m2", meal_slot: "breakfast", name: "had poha", why: "Told in chat, with no amounts to count." },
    { type: "food", ref: "i3", meal_ref: "m1", meal_slot: "lunch", name: "Mixed veg sabzi", why: "Not in the food table, so there are no values for it." },
  ];
  async function open(day: unknown, logs = [lunch.log, chat.log], asked: string | null = null) {
    saveSession(SESSION);
    query.day = asked;
    server({ "GET /nutrition/day": (path: string) => (path.includes("date=") ? day : asked ? counted() : day), "GET /nutrition/food-logs": { meals: logs } });
    render(<FoodPage />);
    await screen.findByRole("link", { name: "Log a meal" });
  }
  const links = () => screen.getAllByRole("link").map((l) => `${l.textContent} ${l.getAttribute("href")}`);

  test("the order from the top: eaten, not counted, meals; the way to log is in the header", async () => {
    await open(counted([chat.meal, lunch.meal], { uncounted: missing }));
    expect([...document.querySelectorAll("h1, h2, h3")].map((h) => h.textContent)).toEqual(["Food", "Eaten today", "Not counted (2)", "Meals", "Breakfast", "Lunch"]);
    expect(within(screen.getByRole("banner")).getByRole("link", { name: "Log a meal" }).getAttribute("href")).toBe("/food/log?day=2026-12-23");
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull(); // on Today only
  });
  test("each entry that isn't counted leads to its own meal", async () => {
    await open(counted([chat.meal, lunch.meal], { uncounted: missing }));
    const card = region("Not counted (2)");
    expect(within(card).getAllByRole("listitem").map((l) => l.textContent)).toEqual(["“had poha”Breakfast. Told in chat, with no amounts to count.Add amounts",
      "Mixed veg sabziLunch. Not in the food table, so there are no values for it.Edit"]);
    expect(within(card).getAllByRole("link").map((l) => l.getAttribute("href"))).toEqual(["/food/log?day=2026-12-23&edit=m2", "/food/log?day=2026-12-23&edit=m1"]);
  });
  test("a meal the form can't open has no button there", async () => {
    await open(counted([chat.meal], { uncounted: [missing[0]] }), []);
    expect(within(region("Not counted (1)")).queryByRole("link")).toBeNull();
  });
  test("every amount says where it comes from, also what isn't counted", async () => {
    await open(counted([lunch.meal], { uncounted: [missing[1]] }));
    const rows = within(screen.getByRole("article", { name: "Lunch" })).getAllByRole("listitem");
    expect(rows.map((r) => r.lastElementChild!.getAttribute("data-how"))).toEqual(["assumed", "you set", "not counted", null]);
    expect(rows[3].textContent).toBe("Dalno amount given");
    expect(readFileSync("components/MealList.module.css", "utf8")).toContain('.foods [data-how]::after { content: " " attr(data-how);'); // drawn from there, or nobody sees it
  });
  test("an earlier day: its own words, no copying and no saved meals", async () => {
    await open(counted([lunch.meal], { date: "2026-12-22", target_state: "not_today", remaining: null }), [lunch.log], "2026-12-22");
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Eaten that day", "Meals that day"]);
    expect(links().filter((l) => /Saved|Log a meal/.test(l))).toEqual(["Log a meal /food/log?day=2026-12-22"]);
    expect(screen.queryByRole("button", { name: "Copy last meal" })).toBeNull();
  });
  test("supportive mode: no bar, no card for what isn't counted, and an empty day says so once", async () => {
    await open({ date: "2026-12-23", meals: [] }, []);
    expect(bar()).toBeNull();
    expect(text()).not.toMatch(/kcal|protein|≈|counted|target/i);
    expect(text().match(/Nothing is logged for this day yet/g)).toHaveLength(1);
    expect(screen.getByRole("link", { name: "Saved meals" })).toBeTruthy();
  });
  test("nothing from the held list is on the page", async () => {
    await open(counted([chat.meal, lunch.meal], { uncounted: missing }));
    expect(text()).not.toMatch(/\bfast(ing)?\b|Less|Usual|More|steps/);
    expect(screen.getByRole("article", { name: "Lunch" }).textContent).not.toMatch(/kcal/);
  });
  test("no way to log while the day isn't known", async () => {
    saveSession(SESSION);
    server({ "GET /nutrition/day": "down", "GET /nutrition/food-logs": { meals: [] } });
    render(<FoodPage />);
    await screen.findByRole("alert");
    expect(screen.queryByRole("link", { name: "Log a meal" })).toBeNull();
  });
  test("a food with no known source of its amount is never shown as the user's own", () => {
    const meal = { ...lunch.meal, foods: [{ ...lunch.meal.foods[1], quantity_provenance: "new" }] };
    render(<MealItemCard meal={meal} log={undefined} supportive={false} day="2026-12-23" tz="Asia/Kolkata" remove={async () => null} />);
    expect(screen.getByRole("listitem").lastElementChild!.getAttribute("data-how")).toBe("assumed");
  });
});
