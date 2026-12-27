// Height in feet and inches on step 2 of setting up. Saved in cm, as always.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, test, vi } from "vitest";
import SetupPage from "../app/setup/page";
import { saveSession } from "../lib/session";
import { exactFeet, heightWords, openHeight, readHeight } from "../lib/setup";
import { api, fresh, SESSION } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
afterEach(() => vi.restoreAllMocks());
const GOAL = { primary_goal: "fat_loss", secondary_goals: [], success: [], target_date: null };
const BODY = { height_cm: 162.6, weight_kg: 62.4, weighed: "other", sex_for_energy: "female", waist_cm: null };
const has = (height_cm: number | null, stage = 2): Parameters<typeof api>[number] =>
  [200, { onboarding_stage: height_cm === null ? 1 : stage, onboarding_stages: 5, goal: GOAL, body: height_cm === null ? null : { ...BODY, height_cm }, training: null, food: null, health: null }];
async function open(...answers: Parameters<typeof api>) {
  saveSession(SESSION);
  const spy = api(...answers);
  render(<SetupPage />);
  await screen.findByText("Set up your plan");
  await waitFor(() => expect(document.body.textContent).not.toContain("Loading"));
  return () => spy.mock.calls.filter(([, i]) => i.method === "PATCH").map(([, i]) => JSON.parse(i.body as string).height_cm);
}
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const unit = (name: string) => fireEvent.click(screen.getByRole("radio", { name }));
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const box = (label: string) => screen.queryByLabelText<HTMLInputElement>(label)?.value;
const boxes = () => [box("Height in cm"), box("Feet"), box("Inches")];
const rest = () => { type("Weight in kg", "62.4"); unit("Another time"); unit("Female"); };
const ft = (feet: string, inches: string) => readHeight({ unit: "ft", height: "163", feet, inches });

describe("the sums", () => {
  test("every whole inch from 4 ft 0 in to 7 ft 6 in comes back as itself", () => {
    for (let n = 48; n <= 90; n++) {
      const [feet, inches] = [Math.floor(n / 12), n % 12];
      const cm = ft(String(feet), String(inches)) as number;
      expect([cm >= 120 && cm <= 230, Math.abs(cm - n * 2.54) <= 0.05001, exactFeet(cm)]).toEqual([true, true, { feet, inches }]);
      expect(openHeight(cm)).toMatchObject({ unit: Number.isInteger(cm) ? "cm" : "ft", feet: String(feet), inches: String(inches) });
    }
    expect([ft("5", "4"), ft(" 5 ", " 4 "), ft("4", "0"), ft("7", "6")]).toEqual([162.6, 162.6, 121.9, 228.6]);
  });
  test("the card says feet and inches only when they are exact", () => {
    expect([162.6, 163, 160, 162.5].map(heightWords)).toEqual(["162.6 cm (5 ft 4 in)", "163 cm", "160 cm (5 ft 3 in)", "162.5 cm"]);
  });
  test.each([
    ["5.4", "", "Use whole feet and inches, like 5 and 4."], ["5.4", "0", "Use whole feet and inches, like 5 and 4."], ["5", "4.5", "Use whole feet and inches, like 5 and 4."], ["", "", "Use whole feet and inches, like 5 and 4."], ["", "64", "Use whole feet and inches, like 5 and 4."],
    ["5", " ", "Type the inches too, or 0 if there are none."], ["5", "12", "Use 0 to 11 inches."], ["3", "11", "Use 4 ft 0 in to 7 ft 6 in."], ["7", "7", "Use 4 ft 0 in to 7 ft 6 in."],
  ])("%s ft %s in is refused", (feet, inches, said) => expect(ft(feet, inches)).toBe(said));
});

describe("the form", () => {
  test("starts in cm; feet and inches are saved in cm and opened again as typed", async () => {
    const sent = await open(has(null), has(162.6));
    expect(boxes()).toEqual(["", undefined, undefined]);
    unit("ft and in");
    expect(boxes()).toEqual([undefined, "", ""]);
    expect(screen.getByRole("group", { name: "Height in feet and inches" })).toBeTruthy();
    type("Feet", "5");
    rest();
    press("Save");
    expect((await screen.findByRole("alert")).textContent).toBe("Height: Type the inches too, or 0 if there are none.");
    expect(sent()).toEqual([]);
    type("Inches", "4");
    press("Save");
    await screen.findByText("Height: 162.6 cm (5 ft 4 in)");
    expect(sent()).toEqual([162.6]);
    press("Change your answers");
    expect(boxes()).toEqual([undefined, "5", "4"]);
  });
  test("163 cm: changing the unit and back never changes it", async () => {
    const sent = await open(has(163), has(163));
    press("Change your answers");
    expect(boxes()).toEqual(["163", undefined, undefined]);
    unit("ft and in");
    expect(boxes()).toEqual([undefined, "", ""]);
    unit("cm");
    expect(boxes()).toEqual(["163", undefined, undefined]);
    press("Save");
    await screen.findByText("Height: 163 cm");
    expect(sent()).toEqual([163]);
  });
  test("an exact height fills the other unit's boxes, and one that isn't leaves nothing old there", async () => {
    await open(has(160));
    press("Change your answers");
    expect(boxes()).toEqual(["160", undefined, undefined]);
    unit("ft and in");
    expect(boxes()).toEqual([undefined, "5", "3"]);
    type("Inches", "4");
    unit("cm");
    expect(boxes()).toEqual(["162.6", undefined, undefined]);
    type("Height in cm", "170");
    unit("ft and in");
    expect(boxes()).toEqual([undefined, "", ""]);
  });
  test("half typed: what is there stays when the unit is changed", async () => {
    await open(has(null));
    type("Height in cm", "16");
    unit("ft and in");
    type("Feet", "5");
    unit("cm");
    expect(box("Height in cm")).toBe("16");
    unit("ft and in");
    expect(boxes()).toEqual([undefined, "5", ""]);
  });
  test("the two boxes stand side by side and bring up the number keys", async () => {
    await open(has(162.6));
    press("Change your answers");
    expect(["Feet", "Inches"].map((l) => screen.getByLabelText<HTMLInputElement>(l).inputMode)).toEqual(["numeric", "numeric"]);
    unit("cm");
    expect(screen.getByLabelText<HTMLInputElement>("Height in cm").inputMode).toBe("decimal");
    expect(readFileSync("components/BodyStageForm.module.css", "utf8")).toContain("repeat(2, minmax(0, 1fr))");
  });
});
