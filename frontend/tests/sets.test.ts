import { describe, expect, test } from "vitest";
import { newOp, type Queue } from "../lib/queue";
import { asLogged, isLoggable, lastUnit, nextIndex, painLevel, readSet, setBody, setWords, shown, stopFor, type Typed, typedFrom } from "../lib/sets";
import { lift, logged, opened, planned, RULES, session, workout } from "./helpers";

const t = (over: Partial<Typed> = {}): Typed => ({ weight: "20", unit: "kg", count: "10", rir: "", warmup: false, pain: null, ...over });
const PAIR = lift("Dumbbell press", { implement_count: 2 });
const BAR = lift("Squat", { load_mode: "barbell", implement_count: null });
const STACK = lift("Leg curl", { load_mode: "stack", implement_count: null });
const BODY = lift("Push-up", { load_type: "bodyweight", load_mode: null, implement_count: null });
const PLANK = lift("Plank", { load_type: "timed", load_mode: null, implement_count: null });
const CARRY = lift("Farmer carry", { load_type: "timed", implement_count: 2 });

describe("what is stored for what is typed", () => {
  test.each([
    ["a barbell", BAR, t({ weight: "42,5" }), { load: 42.5, load_unit: "kg", reps: 10, is_warmup: false }],
    ["one dumbbell", lift("Goblet squat"), t(), { load: 20, load_unit: "kg", reps: 10, is_warmup: false }],
    ["two dumbbells, typed per hand", PAIR, t({ weight: "12.55" }), { load: 25.1, load_unit: "kg", reps: 10, is_warmup: false }],
    ["two dumbbells in lb", PAIR, t({ weight: "22.5", unit: "lb" }), { load: 45, load_unit: "lb", reps: 10, is_warmup: false }],
    ["a slab, never as kg", STACK, t({ weight: "6", unit: "slab", rir: "0" }), { stack_slab: 6, load_unit: "slab", reps: 10, rir: 0, is_warmup: false }],
    ["bodyweight, whatever else is there", BODY, t({ rir: "3", warmup: true }), { reps: 10, rir: 3, is_warmup: true }],
    ["a hold in seconds, no reps left", PLANK, t({ count: "45", rir: "2" }), { duration_seconds: 45, is_warmup: false }],
    ["a carry: weight and seconds", CARRY, t({ count: "30" }), { load: 40, load_unit: "kg", duration_seconds: 30, is_warmup: false }],
  ])("%s", (_n, l, typed, want) => expect(readSet(typed, l)).toEqual(want));

  test.each([
    [BAR, t({ weight: "" }), "Add the weight."], [PAIR, t({ weight: "" }), "Add the weight in each hand."], [BAR, t({ weight: "abc" }), "Use a number for the weight."],
    [BAR, t({ weight: "0" }), "The weight must be more than 0."], [BAR, t({ weight: "501" }), "The weight must be 0 to 500."], [PAIR, t({ weight: "251" }), "The weight in each hand must be 0 to 250."],
    [BAR, t({ weight: "20.125" }), "Use at most 2 decimals for the weight."], [BAR, t({ weight: "45.25", unit: "lb" }), "Use at most 1 decimal for the weight."],
    [STACK, t({ unit: "" }), "Choose how the weight is marked."], [BAR, t({ unit: "slab" }), "Choose how the weight is marked."],
    [STACK, t({ unit: "slab", weight: "2.5" }), "Use a whole number for the slab number."], [STACK, t({ unit: "slab", weight: "51" }), "The slab number must be 1 to 50."],
    [BODY, t({ count: "" }), "Add the reps."], [BODY, t({ count: "101" }), "The reps must be 0 to 100."], [PLANK, t({ count: "0" }), "The seconds must be 1 to 600."], [PLANK, t({ count: "601" }), "The seconds must be 1 to 600."],
  ])("refused: %#", (l, typed, why) => expect(readSet(typed, l)).toBe(why));
});

describe("pain on a set", () => {
  const p = (over = {}) => ({ score: "5", region: "knee", side: "", quality: "", ...over });
  const told = (pain: ReturnType<typeof p>) => {
    const got = readSet(t({ pain }), BAR);
    return typeof got === "string" ? got : got.pain;
  };
  test("a score and a place are needed; side and feel only when told", () => {
    expect(told(p({ score: "" }))).toBe("Choose how bad the pain is.");
    expect(told(p({ region: "" }))).toBe("Choose where it hurts.");
    expect(told(p())).toEqual({ score: 5, region: "knee" });
    expect(told(p({ side: "unsure", quality: "unsure" }))).toEqual({ score: 5, region: "knee" });
    expect(told(p({ side: "left", quality: "sharp" }))).toEqual({ score: 5, region: "knee", side: "left", quality: "sharp" });
    expect("pain" in (readSet(t(), BAR) as object)).toBe(false);
  });
  test("a stored pain comes back into the form as it was told", () => {
    const s = logged("a", { pain: { score: 3, region: "left low back", quality: null } });
    expect(typedFrom(s, BAR).pain).toEqual({ score: "3", region: "low_back", side: "left", quality: "" });
  });
  test.each([[8, "knee", null, "swap"], [9, "knee", null, "red"], [10, "left knee", "dull", "red"], [1, "chest", null, "red"], [1, "head", null, "red"], [4, "knee", null, "swap"],
    [3, "knee", null, "noted"], [3, "knee", "dull", "noted"], [1, "knee", "sharp", "swap"], [2, "low back", "joint", "swap"]])(
    "%i %s %s is %s", (score, region, quality, want) => expect(painLevel(logged("a", { pain: { score, region, quality } }), RULES)).toBe(want));
  test("the numbers are the server's, never this app's", () => {
    expect(painLevel(logged("a", { pain: { score: 7, region: "knee", quality: null } }), { ...RULES, severe_from: 7 })).toBe("red");
    expect(painLevel(logged("a", { pain: { score: 5, region: "knee", quality: null } }), { ...RULES, flag_from: 6 })).toBe("noted");
    expect(painLevel(logged("a"), RULES)).toBeNull();
  });
  test("a red pain stops the workout; the same one sent again with an edit was told before", () => {
    const red = { score: 9, region: "knee", side: "left" };
    const old = logged("a", { pain: { score: 9, region: "left knee", quality: null } });
    expect(stopFor(red, RULES)).toEqual({ text: RULES.stop_text, number: "112" });
    expect(stopFor(red, RULES, old)).toBeUndefined();
    expect(stopFor({ ...red, score: 10 }, RULES, old)).toBeTruthy();
    expect(stopFor(red, RULES, logged("a"))).toBeTruthy();
    expect(stopFor({ score: 8, region: "knee" }, RULES)).toBeUndefined();
    expect(stopFor(undefined, RULES)).toBeUndefined();
  });
});

test("every set gets a new key, and an edit names the set it replaces", () => {
  const said = readSet(t(), BAR);
  if (typeof said === "string") throw new Error(said);
  const [a, b] = [setBody(said, "e", 2), setBody(said, "e", 2, "old")];
  expect(a.idempotency_key).not.toBe(b.idempotency_key);
  expect("replaces_set_id" in a).toBe(false);
  expect(b).toMatchObject({ replaces_set_id: "old", set_index: 2, session_exercise_id: "e" });
});

test("editing starts from the user's own set, per hand", () => {
  expect(typedFrom(logged("a", { load: 40, load_kg: 40, rir: 0 }), PAIR)).toEqual({ weight: "20", unit: "kg", count: "12", rir: "0", warmup: false, pain: null });
  expect(typedFrom(logged("a", { load: null, load_unit: "slab", stack_slab: 6 }), STACK)).toMatchObject({ weight: "6", unit: "slab" });
  expect(typedFrom(logged("a", { load: null, load_unit: null, reps: null, duration_seconds: 45 }), PLANK)).toMatchObject({ weight: "", count: "45" });
});

test.each([
  [logged("a", { load: 40, load_kg: 40, reps: 10, rir: 1 }), PAIR, "40 kg in total, 20 kg in each hand, 10 reps, 1 rep left in you"],
  [logged("a", { load: 45, load_unit: "lb", load_kg: 20.41 }), BAR, "45 lb (20.4 kg), 12 reps"],
  [logged("a", { load: 45, load_unit: "lb", load_kg: null }), BAR, "45 lb, 12 reps"],
  [logged("a", { load: null, load_unit: "slab", stack_slab: 6, load_kg: null }), STACK, "slab 6, 12 reps"],
  [logged("a", { load: null, load_unit: null, reps: 1 }), { ...BODY, per_side: true }, "1 rep on each side"],
  [logged("a", { load: null, load_unit: null, reps: null, duration_seconds: 45 }), PLANK, "45 seconds"],
])("said in words: %#", (s, l, want) => expect(setWords(s, l)).toBe(want));

test("the unit: the last set's, else last time's, else kg; a stack nobody logged is asked about", () => {
  const e = (name: string, l: typeof BAR, over = {}) => ({ ...opened(name, 0), exercise: l, ...over });
  expect(lastUnit(e("a", STACK))).toBe("");
  expect(lastUnit(e("a", BAR))).toBe("kg");
  expect(lastUnit(e("a", STACK, { last_time: { text: null, sets: [{ load_unit: "slab" }] } }))).toBe("slab");
  expect(lastUnit(e("a", BAR, { sets: [logged("x", { load_unit: "lb" })], last_time: { text: null, sets: [{ load_unit: "kg" }] } }))).toBe("lb");
});

test("a kind of exercise it doesn't know can't be logged", () => {
  expect([BAR, PAIR, STACK, BODY, PLANK, CARRY].every(isLoggable)).toBe(true);
  expect(isLoggable({ ...BAR, load_mode: "chain" })).toBe(false);
  expect(isLoggable({ ...BODY, load_type: "distance" })).toBe(false);
});

describe("the open workout with this device's changes on top", () => {
  const body = (over = {}) => ({ idempotency_key: "k", session_exercise_id: "Goblet squat", set_index: 1, is_warmup: false, load: 20, load_unit: "kg", reps: 8, ...over });
  const op = (id: string, over = {}, state: "waiting" | "sent" | "refused" = "waiting") => ({ ...newOp("s1", { kind: "set", body: body(over) }, id), state });
  const q = (...ops: Queue["ops"]): Queue => ({ session: null, ops, finished: null, said: [], once: null });
  const open = workout({ state: "in_progress", open_session: session(opened("Goblet squat", 2)) });
  const sets = (queue: Queue) => shown(open, queue)!.session.exercises[0].sets.map((s) => `${s.id}:${s.mark}`);

  test("each set says where it is", () => {
    expect(sets(q(op("n", { set_index: 3 }), op("r", { set_index: 4 }, "refused"), op("z", { set_index: 5 }, "sent"))))
      .toEqual(["Goblet squat-1:synced", "Goblet squat-2:synced", "n:device", "r:attention", "z:synced"]);
  });
  test("an edit takes its set's place, a delete takes it away", () => {
    expect(sets(q(op("n", { replaces_set_id: "Goblet squat-1" }), newOp("s1", { kind: "delete", set_id: "Goblet squat-2" })))).toEqual(["n:device"]);
  });
  test("what the server already has is not shown twice", () => {
    expect(sets(q(op("x", {}, "sent"), op("Goblet squat-1", { replaces_set_id: "x" }, "sent")))).toEqual(["Goblet squat-1:synced", "Goblet squat-2:synced"]);
  });
  test("another workout's changes stay out of it", () => {
    expect(sets(q({ ...op("n"), sid: "s2" }))).toEqual(["Goblet squat-1:synced", "Goblet squat-2:synced"]);
  });
  test("a refused finish is not closing", () => {
    const end = newOp("s1", { kind: "finish", body: { finished_at: "x" } });
    expect(shown(open, q(end))!.closing).toBe("finish");
    expect(shown(open, q({ ...end, state: "refused" }))!.closing).toBeNull();
  });
  test("one started here has today's targets only while today's plan is the same", () => {
    const start = newOp("w", { kind: "start", body: {} as never });
    const queue: Queue = { ...q(start), session: { id: "w", plan_session_id: "ps", name: "A", started_at: "x", exercises: [{ ...BAR, id: "e", plan_exercise_id: "Goblet squat" }] } };
    const today = workout({ planned: { plan_session_id: "ps", name: "A", est_minutes: 1, exercises: [planned("Goblet squat")] } });
    expect(shown(today, queue)!.session.exercises[0].next?.text).toContain("17.5 kg");
    expect(shown({ ...today, planned: { ...today.planned!, plan_session_id: "other" } }, queue)!.session.exercises[0].next).toBeNull();
    expect(shown({ ...today, planned: null }, queue)!.starting).toBe(true);
  });
});

test("the next number comes after the highest", () => {
  expect(nextIndex([])).toBe(1);
  expect(nextIndex([logged("a", { set_index: 1 }), logged("b", { set_index: 4 })])).toBe(5);
  expect(asLogged(newOp("s", { kind: "set", body: { idempotency_key: "k", session_exercise_id: "e", set_index: 1, is_warmup: false, load: 45, load_unit: "lb", reps: 5 } }) as never).load_kg).toBeNull();
});
