// The shared look (docs/ui-spec-canvas-2026-12-23.md): where colours may stand, light and dark pages, readable text, and how a value says where it comes from.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import WorkoutLayout from "../app/workout/layout";
import { CoachNoteCard } from "../components/CoachNoteCard";
import { ExerciseList } from "../components/ExerciseList";
import { FoodCard } from "../components/FoodCard";
import { MealItemCard } from "../components/MealList";
import { PainFields } from "../components/PainFields";
import { SafetyBanner } from "../components/SafetyBanner";
import { SavedMealCard } from "../components/SavedMeals";
import type { DayMeal, SavedMeal } from "../lib/types";
import { coach, food, fresh, next } from "./helpers";

fresh();
const all = ["app", "components", "lib"].flatMap((d) => (readdirSync(d, { recursive: true }) as string[]).map((f) => `${d}/${f}`)).filter((f) => /\.(css|tsx?)$/.test(f));
const read = (f: string) => readFileSync(f, "utf8");
const plain = (f: string) => read(f).replace(/\/\*[\s\S]*?\*\//g, "");
const GLOBAL = "app/globals.css";
const css = all.filter((f) => f.endsWith(".css"));
const rule = (file: string, name: string) => plain(file).split("}").find((r) => r.split("{")[0].trim() === name)?.split("{")[1] ?? "";
const tokens = (name: string) => Object.fromEntries([...rule(GLOBAL, name).matchAll(/--([a-z-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2]]));
const DAY = tokens(":root");
const NIGHT = { ...DAY, ...tokens(".night, .dark") };
const value = (t: Record<string, string>, name: string): string => t[name].replace(/^var\(--(.+)\)$/, (_, n) => value(t, n));

describe("one source for the look", () => {
  test("a colour is written in globals.css only", () => {
    const found = all.filter((f) => f !== GLOBAL).flatMap((f) => (plain(f).match(/#[0-9a-f]{3,8}\b(?=[;"'\s,)])|\b(rgba?|hsla?|oklch)\(/gi) ?? []).map((c) => `${f}: ${c}`));
    expect(found).toEqual([]);
  });
  test("every colour name used exists", () => {
    const used = css.flatMap((f) => [...plain(f).matchAll(/var\(--([a-z-]+)\)/g)].map((m) => m[1]));
    expect([...new Set(used)].filter((n) => !(n in NIGHT) && !["anek", "anek-more"].includes(n))).toEqual([]);
  });
  test("no shadows, and nothing follows the device's own dark mode", () => {
    for (const f of css) expect(plain(f)).not.toMatch(/shadow|prefers-color-scheme/);
    expect(rule(GLOBAL, ":root")).toContain("color-scheme: light;");
  });
  test("the font comes from this app, with its licence, and no page asks another site for anything", () => {
    for (const f of ["anek-latin.woff2", "anek-latin-extra.woff2", "OFL.txt"]) expect(existsSync(`app/fonts/${f}`)).toBe(true);
    for (const f of all) expect(plain(f)).not.toMatch(/googleapis|gstatic|next\/font\/google|@import/);
    expect(rule(GLOBAL, "body")).toContain("var(--anek-more), var(--anek), system-ui"); // this order, or a device font draws the ≈
  });
  test("every control is at least 44px high", () => {
    const rules = css.flatMap((f) => plain(f).split("}").map((r) => ({ at: `${f} ${r.split("{")[0].trim()}`, px: Number(/min-height:\s*(\d+)/.exec(r)?.[1] ?? NaN), small: /width: 18px|opacity: 0/.test(r) })));
    // Radio buttons and tick boxes are 18px, or unseen and as large as their tile, inside a label that is 44px or more
    expect(rules.filter((r) => r.px < 44 && !r.small).map((r) => r.at)).toEqual([]);
    expect(rules.find((r) => r.at === `${GLOBAL} button, input`)?.px).toBe(48);
    expect(rules.filter((r) => r.px >= 44).length).toBeGreaterThan(15);
  });
});

describe("colours from the spec", () => {
  test("everyday pages are Limewash and white, training pages Gym night", () => {
    expect(DAY).toMatchObject({ page: "#edf2f2", surface: "#ffffff", ink: "#13233a", muted: "#52637a", action: "#2fbf8a", link: "#0a6b4b", ring: "#13233a" });
    expect([value(NIGHT, "page"), NIGHT.surface, NIGHT.field, NIGHT.ink, NIGHT.control]).toEqual(["#13233a", "#0b1728", "#22354f", "#ffffff", "#8fa0b5"]);
    expect(value(NIGHT, "ring")).toBe("#f2b233"); // navy on light, yellow on dark and on Sindoor (decided 27 Dec)
    expect(rule("components/card.module.css", ".safety")).toContain("--ring: var(--ring-on-dark)");
    expect([DAY["off-border"], NIGHT.off, NIGHT["off-border"], NIGHT["off-ink"]]).toEqual(["2px solid #d3dde0", "#0b1728", "1.5px solid #22354f", "#8fa0b5"]);
    expect(rule(GLOBAL, ".night, .dark")).toContain("color-scheme: dark;");
    expect(rule(GLOBAL, "body:has(.night)")).toContain("background: var(--night)");
    expect(rule(GLOBAL, ":focus-visible")).toContain("outline: 3px solid var(--ring); outline-offset: 2px");
  });
  test("the workout pages, and only they, are dark", () => {
    const { container } = render(<WorkoutLayout><p>page</p></WorkoutLayout>);
    expect(container.querySelector(".night p")).toBeTruthy();
    expect(all.filter((f) => /className="night"/.test(read(f)))).toEqual(["app/workout/layout.tsx"]);
  });
  test("the equipment drawing, on training pages", () => {
    expect(["metal", "metal-dark", "metal-light", "metal-end", "plate", "plate-side", "plate-rim", "on-plate"].map((n) => NIGHT[n]))
      .toEqual(["#a9b8cc", "#8fa0b5", "#c3cfdd", "#dce4ec", "#2fbf8a", "#0a6b4b", "#7fddbb", "#0b1728"]);
  });
  test("Sindoor is for a stop only", () => {
    const uses = css.filter((f) => f !== GLOBAL).flatMap((f) => plain(f).split("}").filter((r) => r.includes("var(--stop)")).map((r) => r.split("{")[0].trim()));
    expect(uses).toEqual([".stop", ".safety"]);
    expect(rule("components/card.module.css", ".safety")).toContain("--ink: var(--on-stop)");
  });

  const light = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
    .reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);
  const PAIRS = [["ink", "page"], ["ink", "surface"], ["ink", "field"], ["muted", "page"], ["muted", "surface"], ["link", "page"], ["link", "surface"], ["link", "inset"], ["on-action", "action"],
    ["on-picked", "picked"], ["off-ink", "off"], ["coach", "surface"], ["coach", "page"], ["soft", "page"], ["assumed", "surface"], ["on-stop", "stop"], ["on-call", "call"], ["pain", "surface"], ["pain", "page"]];
  test.each([["day", DAY], ["night", NIGHT]] as const)("text can be read by %s (4.5 to 1 or more)", (when, t) => {
    // Assumed amounts are on food pages and the pain button on training pages
    const pairs = PAIRS.filter(([a]) => !(when === "day" ? ["pain"] : ["assumed"]).includes(a));
    const low = pairs.filter(([a, b]) => {
      const [x, y] = [light(value(t, a)), light(value(t, b))].sort((p, q) => q - p);
      return (x + 0.05) / (y + 0.05) < 4.5;
    });
    expect(low).toEqual([]);
  });
});

describe("where a value comes from", () => {
  const style = (said: string) => /fact|coach|estimate|assumed/.exec(screen.getByText(said).className)?.[0];
  test("a total is an estimate with the ≈ inside the line, what is left is the coach's", () => {
    render(<FoodCard food={food()} />);
    expect(style("≈ 321 kcal")).toBe("estimate");
    expect(style("≈ 21 g")).toBe("estimate");
    const left = screen.getByRole("list", { name: "Left of today's coach target" });
    expect([...left.querySelectorAll("li")].map((li) => li.textContent!.endsWith("Coach"))).toEqual([true, false, false, false]); // once, on the first line
  });
  test("supportive mode: no estimate and no coach tag", () => {
    render(<FoodCard food={{ state: "supportive", meals_logged: 2 }} />);
    expect(document.body.textContent).toBe("Food today2 meals logged");
  });
  const portion = { quantity: 100, unit: "g", portion: null };
  test("a logged food: the user's own amount, the app's guess, or none", () => {
    const foods = [["Paneer", 100, "user_fact"], ["Dal", 150, "estimate"], ["Poha", null, null]].map(([name, quantity, quantity_provenance]) => ({ ...portion, ref: name, name, quantity, quantity_provenance }));
    render(<MealItemCard meal={{ ref: "m", meal_slot: "lunch", eaten_at: "2026-12-23T07:30:00Z", text: null, foods } as unknown as DayMeal} log={undefined} supportive={false}
      day="2026-12-23" tz="Asia/Kolkata" remove={async () => null} />);
    expect([style("100 g"), style("≈ 150 g"), style("no amount given")]).toEqual(["fact", "assumed", undefined]);
  });
  test("a saved food the same", () => {
    const items = [["yours", 100], ["assumed", 150]].map(([amount_is, quantity]) => ({ ...portion, name: "Dal", custom: false, amount_is, quantity }));
    render(<SavedMealCard meal={{ id: "s", name: "Usual", last_used_at: null, items } as unknown as SavedMeal} today="2026-12-23" tz="Asia/Kolkata" supportive={false} remove={async () => null} />);
    expect([style("100 g"), style("≈ 150 g")]).toEqual(["fact", "assumed"]);
  });
  test("a target has the tag; a swap, which is no target, has none", () => {
    const row = (decision: string) => ({ id: decision, name: decision, rest: null, last: null, next: next({ decision, words: ["Words."] } as never) });
    render(<ExerciseList rows={[row("progress"), row("swap")]} />);
    expect(screen.getAllByText("Coach").map((t) => t.closest("li")!.querySelector("h3")!.textContent)).toEqual(["progress"]);
  });
  test("the way to tell a pain has the pain colours", () => {
    render(<PainFields id="p" pain={null} rules={{} as never} had={false} put={() => {}} />);
    expect(screen.getByRole("button", { name: "Something hurt?" }).className).toBe("quiet pain");
  });
  test("the coach's note has the coach's border, and a hold is on Sindoor", () => {
    render(<><CoachNoteCard coach={coach()} /><SafetyBanner safety={{ on_hold: true, emergency_number: "112", holds: [] } as never} /></>);
    expect(screen.getByRole("region", { name: "Coach note" }).className).toMatch(/coach/);
    expect(screen.getByRole("alert").className).toMatch(/safety/);
  });
});
