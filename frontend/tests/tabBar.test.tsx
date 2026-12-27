// The tab bar: which pages have it, what it leads to, and that nothing ends up under it.
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, test, vi } from "vitest";
import CoachPage from "../app/coach/page";
import FoodPage from "../app/food/page";
import MealPage from "../app/food/log/page";
import SavedPage from "../app/food/saved/page";
import BodyPage from "../app/log/page";
import TodayPage from "../app/page";
import SetupPage from "../app/setup/page";
import SignInPage from "../app/signin/page";
import CardioPage from "../app/workout/cardio/page";
import WorkoutPage from "../app/workout/page";
import { stopSync } from "../lib/queue";
import { saveSession } from "../lib/session";
import { api, fresh, router, SESSION } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => router, useSearchParams: () => new URLSearchParams() }));
fresh();
afterEach(() => { cleanup(); stopSync(); });

const bar = () => screen.queryByRole("navigation", { name: "Main" });
const signOut = () => screen.queryByRole("button", { name: "Sign out" });
/** With no answer from the server: the frame of a page must stand by itself. */
function open(Page: () => React.ReactNode, signedIn = true) {
  if (signedIn) saveSession(SESSION);
  api("down", "down", "down", "down");
  render(<Page />);
}

describe("where it stands", () => {
  test.each([["Today", TodayPage], ["Food", FoodPage], ["Coach", CoachPage]] as const)("%s has it, with its own tab marked", async (name, Page) => {
    open(Page);
    await waitFor(() => expect(bar()).toBeTruthy());
    const tabs = [...bar()!.querySelectorAll("a")];
    expect(tabs.map((t) => [t.getAttribute("aria-label") ?? t.textContent, t.getAttribute("href")])).toEqual([["Today", "/"], ["Food", "/food"], ["Train", "/workout"], ["Coach", "/coach"]]);
    expect(tabs.filter((t) => t.getAttribute("aria-current") === "page").map((t) => t.textContent)).toEqual([name]);
    expect(tabs.map((t) => t.querySelectorAll('svg[aria-hidden="true"]').length)).toEqual([1, 1, 1, 1]);
    expect(screen.getByRole("main").className).toMatch(/tabs/);
    expect(screen.getByRole("main").nextElementSibling).toBe(bar()); // after the page, as it is seen
    expect(signOut() !== null).toBe(name === "Today");
  });
  test.each([["the meal form", MealPage, "/food"], ["Saved meals", SavedPage, "/food"], ["sleep and weight", BodyPage, "/"], ["setting up", SetupPage, "/"], ["the workout", WorkoutPage, "/"], ["cardio", CardioPage, "/workout"]] as const)(
    "%s has none, but a way back", async (_name, Page, back) => {
      open(Page);
      expect((await screen.findByRole("link", { name: "Back" })).getAttribute("href")).toBe(back);
      expect([bar(), signOut()]).toEqual([null, null]);
      expect(screen.getByRole("main").className).not.toMatch(/tabs/);
    });
  test("nor has signing in", () => {
    open(SignInPage, false);
    expect(bar()).toBeNull();
  });
});

describe("its look", () => {
  const read = (f: string) => readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const rule = (f: string, at: string) => {
    const found = read(f).split("}").map((r) => r.trim()).find((r) => r.startsWith(`${at} {`));
    if (!found) throw new Error(`no ${at} in ${f}`);
    return found;
  };
  const BAR = "components/TabBar.module.css";
  test("sizes and colours from the canvas, four equal columns", () => {
    expect(read("app/globals.css")).toMatch(/--tab-bar: 76px;/);
    expect(rule(BAR, ".bar")).toMatch(/position: fixed; inset: auto 0 0; .*height: var\(--tab-bar\); border-top: 1px solid var\(--divider\); background: var\(--surface\)/);
    expect(rule(BAR, ".bar > div")).toMatch(/repeat\(4, 1fr\).*max-width: 560px/);
    expect(rule(BAR, ".tab")).toMatch(/height: 100%; color: var\(--muted\); font-size: 0\.8125rem; font-weight: 600/);
    expect(rule(BAR, ".tab[aria-current]")).toContain("color: var(--link)");
    expect(rule(BAR, ".train")).toMatch(/width: 60px; height: 60px; border-radius: 18px; background: var\(--action\); color: var\(--on-action\)/);
  });
  test("pages end above it, what is brought into view stops above it, and Coach's box stands on it", () => {
    expect(rule("components/Shell.module.css", ".tabs")).toContain("padding-bottom: calc(var(--tab-bar) + 24px)");
    expect(rule(BAR, "html:has(.bar)")).toContain("scroll-padding-bottom: calc(var(--tab-bar) + 8px)");
    expect(rule("app/coach/page.module.css", "main:has(.foot)")).toContain("padding-bottom: var(--tab-bar)");
    expect(rule("app/coach/page.module.css", ".foot")).toContain("bottom: var(--tab-bar)");
  });
});
