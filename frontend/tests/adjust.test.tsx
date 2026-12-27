// Slice 6b: the user's own calories, protein and fat before the plan starts. The server takes them as typed or refuses them with the range.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { describe, expect, test, vi } from "vitest";
import { StartingPoint } from "../components/StartingPoint";
import { asChosen, readChosen } from "../lib/plan";
import { saveSession } from "../lib/session";
import { api, assessment, fresh, NO_FIGURES, noWeek, router, SESSION, training } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
type Answer = Parameters<typeof api>[number];
const has = (a: object = {}, t: object = training()): Answer[] => [[200, assessment(a)], [200, t]];
const base = assessment().targets;
const COACH = { kcal: 1850, protein_g: 85, fat_g: 50, carbs_g: 265, floor_applied: false };
const targets = (over: object, ref = "targets-1") => ({ targets: { ...base, ref, value: { ...base.value, ...over } } });
const OWN = targets({ kcal: 1700, protein_g: 90, fat_g: 55, carbs_g: 210, suggested: COACH, rationale: "You chose this yourself. I suggested about 1850 kcal." }, "targets-2");
const CALORIES = { ...targets({ protein_g: null, fat_g: null, carbs_g: null }), notes: ["Check this with your doctor."] };
const OK: Answer = [200, {}];
const range = (field: string, message: string): Answer => [422, { detail: { code: "out_of_range", field, low: 1, high: 2, message } }];
const refuse = (code: string): Answer => [409, { detail: { code, message: "SERVER WORDS" } }];
async function open(...answers: Answer[]) {
  saveSession(SESSION);
  const spy = api(...answers);
  render(<StartingPoint />);
  await waitFor(() => expect(text()).not.toContain("Loading"));
  return () => spy.mock.calls.filter(([, i]) => i.method === "POST").map(([url, i]) => [url.split("/plan/")[1], JSON.parse(i.body as string)]);
}
const text = () => document.body.textContent ?? "";
const button = (name: string) => screen.queryByRole<HTMLButtonElement>("button", { name });
const press = (name: string) => fireEvent.click(button(name)!);
const box = (label: string) => screen.queryByLabelText<HTMLInputElement>(label);
const type = (label: string, value: string) => fireEvent.change(box(label)!, { target: { value } });
const card = () => screen.getByRole("region", { name: "Daily targets" });
const alerts = () => screen.queryAllByRole("alert").map((a) => a.textContent);
const form = () => screen.queryByRole("form", { name: "Your own daily targets" });
const idle = () => waitFor(() => expect(document.querySelectorAll("button:disabled")).toHaveLength(0));
const back = () => act(async () => void document.dispatchEvent(new Event("visibilitychange")));
const KCAL = "Calories a day", PROTEIN = "Protein, in grams", FAT = "Fat, in grams", KEEP = "Keep it as it was", COACHS = "Use the coach's figures", START = "Start my plan", CHANGE = "Change how active your day is";
const TOP = () => screen.getByRole("heading", { name: "Your starting point" });

describe("setting them", () => {
  test("the form has the figures on screen, no box for carbs, and no Start meanwhile", async () => {
    const sent = await open(...has());
    press("Adjust");
    expect([box(KCAL)!.value, box(PROTEIN)!.value, box(FAT)!.value]).toEqual(["1850", "85", "50"]);
    expect(form()!.querySelectorAll("input")).toHaveLength(3);
    expect(document.activeElement).toBe(box(KCAL));
    expect(form()!.textContent).toContain("Carbs are what's left. You see them after saving.");
    expect([button(START), button("Adjust")]).toEqual([null, null]);
    expect(card().textContent).not.toContain("265");
    type(KCAL, "1700");
    expect(text()).not.toMatch(/2\d\d g/); // no carbs are worked out here
    press(KEEP);
    expect(form()).toBeNull();
    expect(card().textContent).toContain("1,850 kcal");
    expect(button(START)).toBeTruthy();
    expect(sent()).toEqual([]);
  });
  test("saved: the user's own, not the coach's, and those are what starts", async () => {
    const sent = await open(...has(), OK, ...has(OWN), OK, ...has({ state: "started", started_on: "2026-12-28", ...OWN }, training({ state: "started", started_on: "2026-12-28" })));
    press("Adjust");
    type(KCAL, "1,700");
    type(PROTEIN, " 90 ");
    type(FAT, "55");
    press("Save");
    expect(button("Save")!.disabled).toBe(true);
    await screen.findByRole("heading", { name: "Your own daily targets" });
    await idle();
    expect(sent()).toEqual([["targets/adjust", { targets_id: "targets-1", kcal: 1700, protein_g: 90, fat_g: 55 }]]);
    expect(within(card()).queryByText("Coach")).toBeNull();
    expect(card().textContent).toContain("1,700 kcal90 g Protein210 g Carbs55 g FatYou chose this yourself. I suggested about 1850 kcal.");
    expect(card().querySelector("details")).toBeNull();
    expect(document.activeElement).toBe(TOP());
    press(START);
    await screen.findByText("Your plan has started");
    expect(sent()[1]).toEqual(["start", { plan_id: "plan-1", targets_id: "targets-2" }]);
    expect([button("Adjust"), button(COACHS)]).toEqual([null, null]);
  });
  test("the coach's figures can come back", async () => {
    const sent = await open(...has(OWN), OK, ...has());
    press(COACHS);
    await screen.findByRole("heading", { name: "Suggested daily targets" });
    expect(sent()).toEqual([["targets/adjust", { targets_id: "targets-2", kcal: 1850, protein_g: 85, fat_g: 50 }]]);
    expect(button(COACHS)).toBeNull();
    expect(within(card()).getByText("Coach")).toBeTruthy();
  });
  test("calories only: one box, no word about carbs, and only calories are sent", async () => {
    const sent = await open(...has(CALORIES), OK, ...has({ ...targets({ kcal: 1700, protein_g: null, fat_g: null, carbs_g: null, suggested: { ...COACH, protein_g: null, fat_g: null, carbs_g: null } }) }), OK, ...has(CALORIES));
    press("Adjust");
    expect(form()!.querySelectorAll("input")).toHaveLength(1);
    expect(form()!.textContent).not.toMatch(/carb|protein|fat/i);
    type(KCAL, "1700");
    press("Save");
    fireEvent.click(await screen.findByRole("button", { name: COACHS }));
    await waitFor(() => expect(button(COACHS)).toBeNull());
    expect(sent().map(([, b]) => b)).toEqual([{ targets_id: "targets-1", kcal: 1700 }, { targets_id: "targets-1", kcal: 1850 }]);
  });
  test("what is typed is read, never repaired", () => {
    const t = { kcal: "1700", protein_g: "90", fat_g: "55" };
    expect(readChosen(t, true)).toEqual({ kcal: 1700, protein_g: 90, fat_g: 55 });
    expect(readChosen({ ...t, protein_g: "0", fat_g: "0" }, true)).toEqual({ kcal: 1700, protein_g: 0, fat_g: 0 }); // the server refuses it, with the range
    for (const kcal of ["", "0", "1700.5", "-1", "lots", "20001"]) expect(readChosen({ ...t, kcal }, false)).toContain("Calories:");
    for (const g of ["", "9.5", "2001"]) {
      expect(readChosen({ ...t, protein_g: g }, true)).toContain("Protein:");
      expect(readChosen({ ...t, fat_g: g }, true)).toContain("Fat:");
    }
    expect(asChosen({ kcal: 1850, protein_g: null, fat_g: null, carbs_g: null })).toEqual({ kcal: 1850 });
  });
  test("a mistake is said, goes once it is typed again, and sends nothing", async () => {
    const sent = await open(...has());
    press("Adjust");
    type(FAT, "");
    press("Save");
    expect(alerts()).toEqual(["Fat: use a whole number of grams, like 50."]);
    type(FAT, "5");
    expect(alerts()).toEqual([]);
    expect(sent()).toEqual([]);
  });
});

describe("when it can't be saved", () => {
  test.each([["kcal", "Choose between 1278 and 1791 calories."], ["carbs_g", "Protein and fat alone are more than these calories. Lower one of them or raise the calories."]])("%s outside the limits: the server's words, and what was typed stays", async (field, message) => {
    const sent = await open(...has(), range(field, message), ...has(), OK, ...has(OWN));
    press("Adjust");
    type(KCAL, "500");
    press("Save");
    await waitFor(() => expect(alerts()).toEqual([message]));
    await idle();
    expect(box(KCAL)!.value).toBe("500");
    expect(document.activeElement).not.toBe(TOP());
    expect(button(START)).toBeNull();
    type(KCAL, "1700");
    press("Save");
    await screen.findByRole("heading", { name: "Your own daily targets" });
    expect(alerts()).toEqual([]);
    expect(sent()).toHaveLength(2);
  });
  test("a message goes when the form is closed, and an earlier one when it is opened", async () => {
    await open(...has(), "down", ...has(), range("kcal", "Choose between 1278 and 1791 calories."), ...has());
    press(START);
    await waitFor(() => expect(alerts()).toHaveLength(1));
    await idle();
    press("Adjust");
    expect(alerts()).toEqual([]);
    press("Save");
    await waitFor(() => expect(alerts()).toEqual(["Choose between 1278 and 1791 calories."]));
    await idle();
    press(KEEP);
    expect(alerts()).toEqual([]);
  });
  test("a lost answer that was saved: the same again goes with the new targets", async () => {
    const sent = await open(...has(), "down", ...has(OWN), OK, ...has(OWN));
    press("Adjust");
    type(KCAL, "1700");
    press("Save");
    await waitFor(() => expect(alerts()[0]).toContain("nothing is ever done twice"));
    await idle();
    expect(box(KCAL)!.value).toBe("1700");
    press("Save");
    await waitFor(() => expect(form()).toBeNull());
    expect(sent().map(([, b]) => [b.targets_id, b.kcal])).toEqual([["targets-1", 1700], ["targets-2", 1700]]);
    expect(alerts()).toEqual([]);
  });
  test("a lost answer to the coach's figures is said at the top", async () => {
    await open(...has(OWN), "down", ...has(OWN));
    press(COACHS);
    await waitFor(() => expect(alerts()[0]).toContain("can't tell whether it worked"));
    await idle();
    expect(document.activeElement).toBe(TOP());
  });
  test.each(["changed", "outdated", "supportive", "on_hold"])("%s: nothing is saved, the form closes and what is current is shown", async (code) => {
    await open(...has(), refuse(code), ...has(targets({ kcal: 1900 }, "targets-3")));
    press("Adjust");
    type(KCAL, "1700");
    press("Save");
    await screen.findByText(/1,900/);
    expect(form()).toBeNull();
    expect(alerts()).toEqual(["Something changed since you opened this page, so your figures were not saved. This is what we have now."]);
    expect(text()).not.toContain("SERVER WORDS");
    expect(document.activeElement).toBe(TOP());
  });
  test("an ended sign-in says nothing about the figures", async () => {
    await open(...has(), [401, {}]);
    press("Adjust");
    press("Save");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
    expect(text()).not.toContain("not saved");
  });
  test("a range is only read from a refusal of a figure", async () => {
    await open(...has(), [422, { detail: { code: "calories_only", message: "SERVER WORDS" } }], ...has(CALORIES));
    press("Adjust");
    press("Save");
    await waitFor(() => expect(alerts()[0]).toContain("were not saved"));
    expect(text()).not.toContain("SERVER WORDS");
  });
});

describe("where it can't be done", () => {
  const states: [string, Answer[]][] = [
    ["waiting for a doctor", has({ state: "clearance_pending", targets: null }, noWeek("clearance_pending"))], ["pregnancy", has(CALORIES, noWeek("pregnancy"))], ["a pause", has(OWN, noWeek("on_hold"))],
    ["no safe exercises", has(OWN, noWeek("no_safe_exercises"))], ["supportive mode", has({ state: "supportive", ...OWN })], ["a week out of date", has(OWN, noWeek("outdated"))],
    ["started", has({ state: "started", started_on: "2026-12-28", ...OWN }, training({ state: "started", started_on: "2026-12-28" }))],
  ];
  test.each(states)("%s: no Adjust and no way back to other figures", async (_, answers) => {
    await open(...answers);
    expect([button("Adjust"), button(COACHS)]).toEqual([null, null]);
  });
  test("supportive mode that begins while the form is open closes it", async () => {
    await open(...has(), ...has({ state: "supportive", ...NO_FIGURES }));
    press("Adjust");
    await back();
    await waitFor(() => expect(form()).toBeNull());
    expect(text()).not.toMatch(/kcal|calorie/i);
    expect(button(START)).toBeTruthy();
  });
  test("a pause that begins meanwhile closes it too", async () => {
    await open(...has(), ...has({}, noWeek("on_hold")));
    press("Adjust");
    await back();
    await waitFor(() => expect(form()).toBeNull());
  });
});

describe("the activity questions", () => {
  test("only someone with their own figures is told that they go", async () => {
    await open(...has(OWN));
    press(CHANGE);
    expect(text()).toContain("If your answers change, you get new suggested targets and your own figures go.");
  });
  test("nobody else is, and the adjust form does not come back after them", async () => {
    await open(...has());
    press("Adjust");
    press(CHANGE);
    expect(text()).not.toContain("your own figures go");
    press(KEEP);
    expect(form()).toBeNull();
    expect(button(START)).toBeTruthy();
  });
});

test("a suggestion that can't be read is not guessed", async () => {
  await open(...has(targets({ suggested: { kcal: "1850" } })));
  expect(alerts()[0]).toContain("can't read the answer");
});

test("the limits fit the backend", () => {
  const routes = readFileSync("../backend/app/api/plan_routes.py", "utf8");
  expect(routes).toContain("kcal: int = Field(ge=1, le=20000, strict=True)");
  for (const k of ["protein_g", "fat_g"]) expect(routes).toContain(`${k}: int | None = Field(default=None, ge=0, le=2000, strict=True)`);
  expect(routes).toContain('"code": "out_of_range"');
});
