// Step 5 of setting up: the health questions, injuries and pain. The server takes it once, so it is read back first.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, test, vi } from "vitest";
import SetupPage from "../app/setup/page";
import { saveSession } from "../lib/session";
import { addInjury, EMPTY_INJURY, type Injury, type InjuryDraft, injuryWords, MOST_INJURIES, MOVES, openInjury, PAIN_CHANGES_FROM, QUESTIONS, readHealth, REGIONS, SEVERE, SEVERE_FROM } from "../lib/setup";
import { api, assessment, fresh, NO_FIGURES, noWeek, router, SESSION } from "./helpers";

vi.mock("next/navigation", async () => {
  const { router } = await import("./helpers");
  return { useRouter: () => router };
});
fresh();
afterEach(() => vi.restoreAllMocks());
type Answer = Parameters<typeof api>[number];
const KEYS = Object.keys(QUESTIONS);
const NONE = Object.fromEntries(KEYS.map((k) => [k, false]));
const FOOD = { diet_pattern: "vegetarian", has_allergies: false, allergies: [], excluded_foods: [], weekday_rules: [], who_cooks: null, meals_per_day: null, food_budget: null, supplements: [],
  from_chat: { diet_patterns: [], weekday_rules: [], allergies: [], excluded_foods: [], supplements: [] } };
const has = (over: object = {}, sex = "female"): Answer => [200, { onboarding_stage: 4, onboarding_stages: 5, goal: { primary_goal: "strength", secondary_goals: [], success: [], target_date: null },
  body: { height_cm: 163, weight_kg: 62.4, weighed: "other", sex_for_energy: sex, waist_cm: null }, training: { experience: "beginner", training_days: 3, session_minutes: 45, training_location: "gym", equipment: [] }, food: FOOD, health: null, ...over }];
/** What the starting point is given once all steps are done. */
const START: Answer[] = [[200, assessment({ state: "not_started", ...NO_FIGURES })], [200, noWeek("not_started")]];
const WAITS: Answer[] = [[200, assessment({ state: "not_started", ...NO_FIGURES })], [200, noWeek("clearance_pending", { notes: ["Your plan comes after that."] })]];
const done = (needs_doctor_clearance: boolean) => has({ onboarding_stage: 5, health: { parq: NONE, needs_doctor_clearance } });
async function open(...answers: Answer[]) {
  saveSession(SESSION);
  const spy = api(...answers);
  render(<SetupPage />);
  await waitFor(() => expect(text()).not.toContain("Loading"));
  return () => spy.mock.calls.filter(([, i]) => i.method === "PATCH").map(([, i]) => JSON.parse(i.body as string));
}
const text = () => document.body.textContent ?? "";
const button = (name: string) => screen.queryByRole<HTMLButtonElement>("button", { name });
const press = (name: string) => fireEvent.click(button(name)!);
const pick = (asks: string | RegExp, name: string) => fireEvent.click(within(screen.getByRole("group", { name: asks })).getByLabelText(name));
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const alerts = () => screen.queryAllByRole("alert").map((a) => a.textContent);
const form = () => screen.queryByRole("form", { name: "Your health" });
const card = () => [...screen.getByRole("region", { name: "Your health" }).querySelectorAll("p")].map((p) => p.textContent);
const lines = () => [...(screen.queryByRole("list", { name: "Your injuries and pain" })?.querySelectorAll("span") ?? [])].map((s) => s.textContent);
const CHECK = "Check your answers", PREGNANT = "Are you pregnant?", INJURIES = "Any injuries or pain now?", ADD = "Add an injury or pain", WHERE = "Where is it?", WHAT = "What is it?", MOVED = /Which movements/, SINCE = /When did it start/, SLEEP = /How many hours do you usually sleep/, STRESS = /How stressed/;
const noToAll = (but: string[] = []) => KEYS.forEach((k) => pick(QUESTIONS[k][0], but.includes(k) ? "Yes" : "No"));
const pain = (region: string, kind: string, score: string) => { type(WHERE, region); pick(WHAT, kind); pick(/How bad/, score); };
const FINISHED = /You've answered all 5 steps/;

describe("the questions", () => {
  test("nothing is chosen, what a yes means is said to everyone, and nothing is said again after one", async () => {
    await open(has());
    expect(screen.getByRole("heading", { name: "Step 5 of 5: Your health" })).toBeTruthy();
    expect(form()!.querySelectorAll("input:checked")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: ADD })).toBeNull();
    expect(text()).toContain("If you answer yes to any of the health questions, please check with a doctor before you start training.");
    expect(text()).toContain("Chest pain or feeling faint right now? Don't fill this in: call 112.");
    const before = text();
    for (const k of KEYS) pick(QUESTIONS[k][0], "Yes");
    expect(text()).toBe(before);
  });
  test("every one is asked for by name, in order, and nothing is sent", async () => {
    const sent = await open(has());
    for (const [asks, answer] of [...KEYS.map((k) => [QUESTIONS[k][0], "No"]), [PREGNANT, "Prefer not to say"], [INJURIES, "No"]]) {
      press(CHECK);
      expect(alerts()).toEqual([`Please answer: ${asks}`]);
      pick(asks, answer);
      expect(alerts()).toEqual([]);
    }
    press(CHECK);
    expect(form()).toBeNull();
    expect(sent()).toEqual([]);
  });
  test("pregnancy is not asked for Male, and is for Prefer not to say", async () => {
    await open(has({}, "male"));
    expect(screen.queryByRole("group", { name: PREGNANT })).toBeNull();
    noToAll();
    pick(INJURIES, "No");
    press(CHECK);
    expect(card()).toEqual(["You answered no to all seven health questions.", "Injuries or pain: none"]);
  });
  test("asked when step 2 says so", async () => {
    await open(has({}, "undisclosed"));
    expect(screen.getByRole("group", { name: PREGNANT })).toBeTruthy();
  });
});

describe("read back, then sent once", () => {
  test("all no", async () => {
    const sent = await open(has(), done(false), ...START);
    noToAll();
    pick(PREGNANT, "No");
    pick(INJURIES, "No");
    press(CHECK);
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: CHECK }));
    expect(text()).toContain("After you tap Finish, these five steps can't be changed here.");
    expect(card()).toEqual(["You answered no to all seven health questions.", "Pregnant: no", "Injuries or pain: none"]);
    expect(sent()).toEqual([]);
    press("Finish");
    await screen.findByText(FINISHED);
    expect(sent()).toEqual([{ stage: "health", parq: NONE, has_injuries: false, injuries: [], pregnant: false }]);
    await screen.findByRole("form", { name: "How active your day is" });
    expect(text()).not.toMatch(/doctor/i);
    expect(button("Change your food")).toBeNull();
    expect(JSON.stringify(localStorage)).not.toMatch(/parq|chest|pregnan/);
  });
  test("a yes, a pregnancy, an injury, sleep and stress", async () => {
    const sent = await open(has(), done(true), ...WAITS);
    noToAll(["chest_pain", "prescribed_medication"]);
    pick(PREGNANT, "Yes");
    pick(INJURIES, "Yes");
    press(ADD);
    expect(document.activeElement).toBe(screen.getByLabelText(WHERE));
    pain("low_back", "An injury", "5");
    pick(MOVED, MOVES.squat);
    pick(MOVED, MOVES.hinge);
    pick(MOVED, MOVES.squat);
    pick(MOVED, MOVES.squat);
    type(SINCE, "2026-11-02");
    press("Add this");
    const line = "Lower back injury: 5/10, brought on by: squatting; bending forward or lifting from the floor, since 2 November 2026";
    expect(lines()).toEqual([line]);
    expect(document.activeElement).toBe(button(ADD));
    type(SLEEP, "6,5");
    pick(STRESS, "4");
    press(CHECK);
    expect(card()).toEqual(["Yes: chest pain", "Yes: prescribed medicine", "No to the other health questions", "Pregnant: yes", line, "Usual sleep: 6.5 hours", "Usual stress: 4 of 5"]);
    press("Finish");
    await screen.findByText(FINISHED);
    expect(sent()).toEqual([{ stage: "health", parq: { ...NONE, chest_pain: true, prescribed_medication: true }, has_injuries: true, pregnant: true, sleep_typical_hours: 6.5, stress_typical: 4,
      injuries: [{ region: "low_back", kind: "injury", provoking_movements: ["squat", "hinge"], intensity: 5, onset_date: "2026-11-02" }] }]);
    const wait = within(await screen.findByRole("region", { name: "Before you train" }));
    expect(wait.getByText("Waiting for a doctor's OK")).toBeTruthy();
    expect(wait.getByRole("link", { name: "Has a doctor checked you? Tell the coach." }).getAttribute("href")).toBe("/coach");
    expect(text()).not.toMatch(/plan (after|comes)/); // in pregnancy there is none, also after a doctor's OK
  });
  test("Change these answers goes back with everything still there; prefer not to say is sent as nothing", async () => {
    const sent = await open(has(), done(false), ...START);
    noToAll();
    pick(PREGNANT, "Prefer not to say");
    pick(INJURIES, "No");
    type(SLEEP, "8");
    press(CHECK);
    expect(card()).toContain("Pregnant: prefer not to say");
    press("Change these answers");
    expect(form()!.querySelectorAll("input:checked")).toHaveLength(9);
    expect((screen.getByLabelText(SLEEP) as HTMLInputElement).value).toBe("8");
    pick(QUESTIONS.chest_pain[0], "Yes");
    expect(form()).toBeTruthy();
    press(CHECK);
    press("Finish");
    await screen.findByText(FINISHED);
    expect(sent()[0].parq.chest_pain).toBe(true);
    expect(sent()[0]).not.toHaveProperty("pregnant");
  });
  test("all seven yes: no line about the others", async () => {
    await open(has({}, "male"));
    noToAll(KEYS);
    pick(INJURIES, "No");
    press(CHECK);
    expect(card()).toEqual([...KEYS.map((k) => `Yes: ${QUESTIONS[k][1]}`), "Injuries or pain: none"]);
  });
  test("an earlier step can still be changed; if pregnancy is then asked, the form is back and answering it skips nothing", async () => {
    await open(has({}, "male"), has({}, "female"));
    noToAll();
    pick(INJURIES, "No");
    press(CHECK);
    press("Change your answers");
    expect(screen.queryByRole("heading", { name: CHECK })).toBeNull();
    press("Save");
    await screen.findByRole("group", { name: PREGNANT });
    pick(PREGNANT, "Yes");
    expect(form()).toBeTruthy();
    press(CHECK);
    expect(card()).toContain("Pregnant: yes");
  });
});

describe("injuries and pain", () => {
  const start = async () => {
    const sent = await open(has({}, "male"), done(false), ...START);
    noToAll();
    pick(INJURIES, "Yes");
    return sent;
  };
  test("yes needs one, a started one stops, and No sends none", async () => {
    const sent = await start();
    press(CHECK);
    expect(alerts()).toEqual(["Add your injury or pain, or answer No."]);
    press(ADD);
    expect(alerts()).toEqual([]);
    type(WHERE, "knee");
    press(CHECK);
    expect(alerts()).toEqual(["You started an injury or pain but didn't finish it. Finish it, or tap Cancel under it."]);
    pick(WHAT, "Pain");
    expect(alerts()).toEqual([]);
    pick(/How bad/, "2");
    press("Add this");
    press(ADD);
    pick(INJURIES, "No"); // out of sight, and No is an answer
    press(CHECK);
    press("Finish");
    await screen.findByText(FINISHED);
    expect(sent()[0]).toMatchObject({ has_injuries: false, injuries: [] });
  });
  test("each missing answer is asked for; 0 is only for an injury", async () => {
    await start();
    press(ADD);
    expect(screen.queryByRole("group", { name: /How bad/ })).toBeNull();
    for (const [says, then] of [["Choose where it is.", () => type(WHERE, "knee")], ["Choose whether it is pain or an injury.", () => pick(WHAT, "An injury")], ["Choose how bad the pain is now.", () => pick(/0 is none/, "0")]] as const) {
      press("Add this");
      expect(alerts()).toEqual([says]);
      then();
      expect(alerts()).toEqual([]);
    }
    pick(WHAT, "Pain");
    expect(within(screen.getByRole("group", { name: /1 is very mild/ })).queryByLabelText("0")).toBeNull();
    press("Add this");
    expect(alerts()).toEqual(["Choose how bad the pain is now."]);
    pick(/How bad/, "3");
    pick(WHAT, "An injury");
    press("Add this");
    expect(lines()).toEqual(["Knee injury: 3/10"]);
  });
  test("9 and 10: said at once with the way to the coach, and it can't be added", async () => {
    await start();
    press(ADD);
    pain("knee", "Pain", "8");
    expect(alerts()).toEqual([]);
    for (const n of ["9", "10"]) {
      pick(/How bad/, n);
      expect(alerts()[0]).toContain(SEVERE);
      expect(within(screen.getByRole("alert")).getByRole("link", { name: "Open the coach" }).getAttribute("href")).toBe("/coach?ask=1");
      expect([button("Add this"), screen.queryByRole("group", { name: MOVED })]).toEqual([null, null]);
    }
    press("Cancel");
    expect([alerts(), lines(), document.activeElement]).toEqual([[], [], button(ADD)]);
  });
  test("what leaving the movements empty does is said as it is: mild pain changes nothing by itself", async () => {
    await start();
    press(ADD);
    const hint = () => document.getElementById("injury-moves")!.textContent;
    const ALL = "and it leaves out the exercises that load this area.", MILD = "Mild pain alone doesn't change your plan.";
    expect(hint()).toContain(ALL);
    pain("knee", "Pain", "3");
    expect(hint()).toContain(MILD);
    expect(hint()).not.toContain(ALL);
    pick(/How bad/, "4");
    expect(hint()).toContain(ALL);
    pick(/How bad/, "3");
    pick(WHAT, "An injury");
    expect(hint()).toContain(ALL);
  });
  test("somewhere else goes to the coach, and says what is lost", async () => {
    await start();
    press(ADD);
    const hint = document.getElementById("injury-elsewhere")!;
    expect(hint.textContent).toContain("Somewhere else, like your chest, head or belly?");
    expect(hint.textContent).toContain("not kept when you leave the page");
    expect(screen.getByRole("link", { name: "Open the coach" }).getAttribute("href")).toBe("/coach?ask=1");
  });
  test("changed in its place, cancelled, removed; each once", async () => {
    await start();
    press(ADD);
    pain("knee", "Pain", "3");
    press("Add this");
    press(ADD);
    pain("knee", "Pain", "5");
    press("Add this");
    expect(alerts()).toEqual(["Knee pain is in your list already. Change it there."]);
    pick(WHAT, "An injury");
    press("Add this");
    expect(lines()).toEqual(["Knee pain: 3/10", "Knee injury: 5/10"]);
    press("Change knee pain");
    expect([(screen.getByLabelText(WHERE) as HTMLSelectElement).value, button("Remove knee injury"), button(ADD)]).toEqual(["knee", null, null]);
    type(WHERE, "hip");
    press("Change this");
    expect(lines()).toEqual(["Hip pain: 3/10", "Knee injury: 5/10"]);
    press("Change hip pain");
    pick(/How bad/, "7");
    press("Cancel");
    expect(lines()[0]).toBe("Hip pain: 3/10");
    button("Remove hip pain")!.focus();
    press("Remove hip pain");
    expect([lines(), document.activeElement]).toEqual([["Knee injury: 5/10"], button(ADD)]);
  });
  test("a half typed date is asked about, never lost unseen", async () => {
    await start();
    press(ADD);
    pain("knee", "Pain", "3");
    const date = screen.getByLabelText(SINCE);
    Object.defineProperty(date, "validity", { value: { badInput: true }, configurable: true });
    press("Add this");
    expect([alerts(), lines()]).toEqual([["Finish the start date, or clear it."], []]);
  });
  test("ten at most", async () => {
    await start();
    for (const region of Object.keys(REGIONS).slice(0, MOST_INJURIES)) { press(ADD); pain(region, "Pain", "2"); press("Add this"); }
    press(ADD);
    expect([lines().length, alerts(), screen.queryByLabelText(WHERE)]).toEqual([10, ["You can add up to 10. Tell the coach about the others in chat."], null]);
    press("Remove neck pain");
    expect(alerts()).toEqual([]);
  });
});

describe("a save that fails", () => {
  const ready = async (...answers: Answer[]) => {
    const sent = await open(has({}, "male"), ...answers);
    noToAll();
    pick(INJURIES, "No");
    press(CHECK);
    return sent;
  };
  test("no answer: the same again, and already finished shows what was stored", async () => {
    const sent = await ready("down", [409, { detail: "onboarding is finished: make changes in chat" }], done(true), ...WAITS);
    press("Finish");
    expect((await screen.findByRole("alert")).textContent).toContain("can't tell whether this was saved");
    press("Finish");
    await screen.findByText(FINISHED);
    expect(sent()[1]).toEqual(sent()[0]);
    expect(await screen.findByText("Waiting for a doctor's OK")).toBeTruthy();
  });
  test("while it is sent nothing else can be tapped", async () => {
    await ready([500, {}]);
    press("Finish");
    expect(["Finish", "Change these answers", "Change your food", "Change your training"].map((b) => button(b)!.disabled)).toEqual([true, true, true, true]);
    await screen.findByRole("alert");
  });
  test.each<[Answer, string]>([[[422, { detail: { code: "say_it_in_chat", message: "Pain that bad" } }], SEVERE], [[422, { detail: "onset_date must be a date between your birth date and today" }], "A start date must be between your birth date and today."], [[422, { detail: [] }], "check your answers"]])(
    "refused: %o", async (answer, says) => {
      await ready(answer);
      press("Finish");
      const alert = await screen.findByRole("alert");
      expect(alert.textContent).toContain(says);
      expect(within(alert).queryByRole("link")?.getAttribute("href") ?? null).toBe(says === SEVERE ? "/coach?ask=1" : null); // the chat itself: setup isn't done
      press("Change these answers");
      expect(form()).toBeTruthy();
    });
  test("an ended sign-in goes to sign in", async () => {
    await ready([401, { detail: "session expired or signed out" }]);
    press("Finish");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/signin"));
  });
  test("a refusal of step 4 is said there alone", async () => {
    await ready([422, { detail: [] }]);
    press("Change your food");
    expect(screen.queryByRole("heading", { name: CHECK })).toBeNull();
    press("Save");
    await screen.findByRole("alert");
    expect(document.querySelectorAll('[role="alert"]')).toHaveLength(1);
    press("Keep it as it was");
    expect(screen.getByRole("heading", { name: CHECK })).toBeTruthy();
  });
});

test.each([undefined, {}, { needs_doctor_clearance: null }, { needs_doctor_clearance: "no" }])("whether a doctor must check first is never guessed: %o", async (health) => {
  await open(has({ onboarding_stage: 5, health }));
  expect(button("Try again")).toBeTruthy();
  expect(text()).not.toMatch(FINISHED);
});

describe("in lib/setup.ts", () => {
  const draft = (over: Partial<InjuryDraft>): InjuryDraft => ({ ...EMPTY_INJURY, region: "knee", kind: "pain", score: 4, ...over });
  test("severe pain is refused there too, and opening one gives back the same", () => {
    expect([addInjury([], draft({ score: 9 })), addInjury([], draft({ score: 8 }))]).toEqual([SEVERE, [{ region: "knee", kind: "pain", provoking_movements: [], intensity: 8 }]]);
    const i: Injury = { region: "upper_back", kind: "injury", provoking_movements: ["hinge", "core"], intensity: 0, onset_date: "2020-01-31" };
    expect(addInjury([i], openInjury(i))).toEqual([i]);
    expect(injuryWords(i)).toBe("Upper back injury: 0/10, brought on by: bending forward or lifting from the floor; core work, like planks");
  });
  test.each([["2", 2], ["14", 14], ["", undefined]])("sleep %s", (sleep, hours) => {
    expect(readHealth({ parq: NONE, pregnant: null, has: false, injuries: [], draft: null, sleep, stress: null })).toEqual({ parq: NONE, has_injuries: false, injuries: [], ...(hours && { sleep_typical_hours: hours }) });
  });
  test.each(["1", "14.5", "eight"])("sleep %s is asked about", (sleep) => {
    expect(readHealth({ parq: NONE, pregnant: null, has: false, injuries: [], draft: null, sleep, stress: null })).toMatch(/^Sleep: Use /);
  });
});

test("the ways to the coach are a full line to tap", () => {
  for (const f of ["InjuryFields", "HealthStageForm", "FoodStageForm"]) for (const [link] of readFileSync(`components/${f}.tsx`, "utf8").matchAll(/<Link [^>]*>/g)) expect(link).toContain("className={card.open}");
});

describe("the backend's own words", () => {
  const health = readFileSync("../backend/app/domain/health.py", "utf8");
  const routes = readFileSync("../backend/app/api/routes.py", "utf8");
  const tuple = (name: string) => [...new RegExp(`^${name} = \\(([^)]*)\\)`, "m").exec(health)![1].matchAll(/"(\w+)"/g)].map((m) => m[1]);
  test("questions, body parts and movements", () => {
    expect(tuple("PARQ_QUESTIONS")).toEqual(KEYS);
    expect(tuple("BODY_REGIONS")).toEqual(Object.keys(REGIONS));
    expect(tuple("MOVEMENT_PATTERNS").sort()).toEqual(Object.keys(MOVES).sort());
  });
  test("limits", () => {
    expect(health).toContain(`\nPAIN_FLAG_FROM = ${PAIN_CHANGES_FROM}\n`);
    expect(readFileSync("../backend/app/domain/safety.py", "utf8")).toMatch(new RegExp(`^SEVERE_PAIN_FROM = ${SEVERE_FROM}\\b`, "m"));
    for (const line of [`injuries: list[InjuryIn] = Field(default_factory=list, max_length=${MOST_INJURIES})`, "sleep_typical_hours: float | None = Field(default=None, ge=2, le=14)", "stress_typical: int | None = Field(default=None, ge=1, le=5)"]) expect(routes).toContain(line);
  });
});
