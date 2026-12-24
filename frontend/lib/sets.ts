// One set of an exercise: what is typed, checked, and said. A weight is stored as the total; two dumbbells are typed per hand.
import { cardioAsLogged } from "./cardio";
import { deletes, newKey, replaces, type LocalSession, type Op, type Queue, type SetBody, type Stop } from "./queue";
import type { Lift, LoggedCardio, LoggedSet, OpenExercise, OpenSession, PainRules, Workout } from "./types";

const MODES = ["barbell", "dumbbell", "stack", "pack"];
/** The server's own ranges (0027 and SetIn): it checks them again. */
const MAX = { kg: 500, lb: 1102, slab: 50, reps: 100, seconds: 600 };
export const MAX_SETS = 50;

/** False for a kind of exercise this version can't log. */
export const isLoggable = (l: Lift) => ["external", "bodyweight", "timed", "band"].includes(l.load_type) && (l.load_mode === null || MODES.includes(l.load_mode));
export const isTimed = (l: Lift) => l.load_type === "timed";
export const hands = (l: Lift) => (l.load_mode === "dumbbell" ? (l.implement_count ?? 1) : 1);
export const round = (n: number) => Math.round(n * 100) / 100;
export const said = (n: number) => n.toLocaleString("en-IN", { maximumFractionDigits: 2 });
export const count = (n: number, one: string) => `${said(n)} ${one}${n === 1 ? "" : "s"}`;

/** pain: null while nothing hurt. */
export type TypedPain = { score: string; region: string; side: string; quality: string };
export type Typed = { weight: string; unit: string; count: string; rir: string; warmup: boolean; pain: TypedPain | null };
export const EMPTY: Omit<Typed, "unit"> = { weight: "", count: "", rir: "", warmup: false, pain: null };
type Pain = NonNullable<SetBody["pain"]>;

export function number(text: string, low: number, high: number, what: string, decimals = 0): number | string {
  const t = text.trim().replace(",", ".");
  if (!t) return `Add the ${what}.`;
  if (!/^\d+(\.\d+)?$/.test(t)) return `Use a number for the ${what}.`;
  if ((t.split(".")[1] ?? "").length > decimals) return decimals ? `Use at most ${count(decimals, "decimal")} for the ${what}.` : `Use a whole number for the ${what}.`;
  const n = Number(t);
  return n < low || n > high ? `The ${what} must be ${said(low)} to ${said(high)}.` : n;
}

/** The weight typed and what is stored for it, or what is wrong. */
export function readWeight(t: Pick<Typed, "weight" | "unit">, lift: Lift): Pick<SetBody, "load" | "load_unit" | "stack_slab"> | string {
  if (!["kg", "lb", ...(lift.load_mode === "stack" ? ["slab"] : [])].includes(t.unit)) return "Choose how the weight is marked.";
  if (t.unit === "slab") {
    const slab = number(t.weight, 1, MAX.slab, "slab number");
    return typeof slab === "string" ? slab : { load_unit: "slab", stack_slab: slab };
  }
  const n = hands(lift);
  const each = number(t.weight, 0, MAX[t.unit as "kg" | "lb"] / n, n > 1 ? "weight in each hand" : "weight", t.unit === "kg" ? 2 : 1);
  if (each === 0) return "The weight must be more than 0.";
  return typeof each === "string" ? each : { load: round(each * n), load_unit: t.unit };
}

/** What the set says, ready to send, or what is wrong with it. */
export function readSet(t: Typed, lift: Lift): Omit<SetBody, "idempotency_key" | "session_exercise_id" | "set_index"> | string {
  const weight = lift.load_mode === null ? {} : readWeight(t, lift);
  if (typeof weight === "string") return weight;
  const n = isTimed(lift) ? number(t.count, 1, MAX.seconds, "seconds") : number(t.count, 0, MAX.reps, "reps");
  if (typeof n === "string") return n;
  const wrong = painProblem(t.pain);
  if (wrong) return wrong;
  return { ...weight, ...(isTimed(lift) ? { duration_seconds: n } : { reps: n, ...(t.rir !== "" && { rir: Number(t.rir) }) }), is_warmup: t.warmup, ...(t.pain && { pain: readPain(t.pain) }) };
}
export const painProblem = (p: TypedPain | null) => (p?.score === "" ? "Choose how bad the pain is." : p?.region === "" ? "Choose where it hurts." : null);
export const readPain = ({ score, region, side, quality }: TypedPain): Pain => ({ score: Number(score), region, ...(isTold(side) && { side }), ...(isTold(quality) && { quality }) });
const isTold = (x: string) => x !== "" && x !== "unsure";

/** Always under a new key: a set that was sent is never changed in place. */
export const setBody = (said: Exclude<ReturnType<typeof readSet>, string>, exercise: string, index: number, replaces?: string): SetBody =>
  ({ idempotency_key: newKey(), session_exercise_id: exercise, set_index: index, ...said, ...(replaces && { replaces_set_id: replaces }) });

/** The pain told with a set or cardio, back in the form: an edit must send it again, because the server takes a replaced set's pain report away with it. */
export function painOf({ pain }: Told): TypedPain | null {
  if (!pain) return null;
  const [, side, part] = /^(?:(left|right) )?(.+)$/.exec(pain.region)!;
  return { score: String(pain.score), region: part.replaceAll(" ", "_"), side: side ?? "", quality: pain.quality ?? "" };
}

type Told = Pick<LoggedSet, "pain">;
const isRed = (p: Pick<Pain, "score" | "region">, rules: PainRules) => p.score >= rules.severe_from || rules.red_regions.includes(p.region);
/** What a told pain means by the server's own rules: red stops the workout, swap takes exercises out, noted changes nothing. */
export function painLevel(s: Told, rules: PainRules): "red" | "swap" | "noted" | null {
  const told = painOf(s);
  if (!told) return null;
  const p = readPain(told);
  return isRed(p, rules) ? "red" : p.score >= rules.flag_from || rules.flag_qualities.includes(p.quality ?? "") ? "swap" : "noted";
}
/** The words that stop the workout, for a red pain this set tells first. The same pain sent again with an edit was told before. */
export function stopFor(pain: SetBody["pain"], rules: PainRules, old?: Told): Stop | undefined {
  const before = old && painOf(old);
  if (!pain || !isRed(pain, rules) || (before && JSON.stringify(readPain(before)) === JSON.stringify(pain))) return undefined;
  return { text: rules.stop_text, number: rules.emergency_number };
}

/** A set the user logged, back in the form to edit it. */
export function typedFrom(s: LoggedSet, lift: Lift): Typed {
  const weight = s.load_unit === "slab" ? s.stack_slab : s.load === null ? null : round(s.load / hands(lift));
  return {
    weight: weight === null ? "" : String(weight), unit: s.load_unit ?? "kg", count: String((isTimed(lift) ? s.duration_seconds : s.reps) ?? ""),
    rir: s.rir === null ? "" : String(s.rir), warmup: s.is_warmup, pain: painOf(s),
  };
}

/** The unit this exercise's weight was last marked in. A stack nobody has logged has none, so the user is asked. */
export const lastUnit = (e: OpenExercise): string =>
  e.sets.at(-1)?.load_unit ?? e.last_time?.sets?.at(-1)?.load_unit ?? (e.exercise.load_mode === "stack" ? "" : "kg");

/** "40 kg in total, 20 kg in each hand, 10 reps". A slab is never given a weight, and lb gets its kg from the server. */
export function setWords(s: LoggedSet, lift: Lift): string {
  const n = hands(lift);
  const kg = s.load_unit === "lb" && s.load_kg !== null ? ` (${said(Math.round(s.load_kg * 10) / 10)} kg)` : "";
  const weight = s.load_unit === "slab" ? `slab ${s.stack_slab}` : s.load === null ? null
    : `${said(s.load)} ${s.load_unit}${kg}${n > 1 ? ` in total, ${said(round(s.load / n))} ${s.load_unit} in each hand` : ""}`;
  const done = s.duration_seconds !== null ? count(s.duration_seconds, "second") : s.reps === null ? null : count(s.reps, "rep");
  return [weight, done && done + (lift.per_side ? " on each side" : ""), s.rir !== null && `${count(s.rir, "rep")} left in you`, s.pain && `${s.pain.region} pain ${s.pain.score} out of 10`].filter(Boolean).join(", ");
}

// ---------- the open workout: the server's copy with this device's changes on top ----------
export type Mark = "synced" | "device" | "attention";
export const MARK: Record<Mark, string> = { synced: "Synced", device: "Saved on device", attention: "Needs attention" };
const markOf = (o: Op): Mark => (o.state === "refused" ? "attention" : o.state === "sent" ? "synced" : "device");
export type ShownSet = LoggedSet & { mark: Mark };
export type ShownCardio = LoggedCardio & { mark: Mark };
export type ShownExercise = Omit<OpenExercise, "sets"> & { sets: ShownSet[] };
export type Shown = {
  session: Omit<OpenSession, "exercises" | "cardio" | "notes"> & { exercises: ShownExercise[]; cardio: ShownCardio[]; note: { text: string; mark: Mark } | null };
  starting: boolean; // the server has not been told yet
  closing: "finish" | "abandon" | null;
};

export const asLogged = (op: Extract<Op, { kind: "set" }>): LoggedSet => ({
  id: op.id, set_index: op.body.set_index, is_warmup: op.body.is_warmup, load: op.body.load ?? null, load_unit: op.body.load_unit ?? null,
  stack_slab: op.body.stack_slab ?? null, load_kg: op.body.load_unit === "kg" ? (op.body.load ?? null) : null, reps: op.body.reps ?? null,
  duration_seconds: op.body.duration_seconds ?? null, rir: op.body.rir ?? null,
  pain: painSaid(op.body.pain),
});
/** A pain as the server gives it back: its place in words. */
export const painSaid = (p: SetBody["pain"]): LoggedSet["pain"] =>
  (p ? { score: p.score, region: `${p.side ? `${p.side} ` : ""}${p.region.replaceAll("_", " ")}`, quality: p.quality ?? null } : null);

/** A workout started here that the server may not have yet. Its targets are today's plan's, and only while it has them. */
function local(s: LocalSession, w: Workout): OpenSession {
  const today = new Map((w.planned?.plan_session_id === s.plan_session_id ? w.planned.exercises : []).map((e) => [e.plan_exercise_id, e]));
  return {
    id: s.id, started_at: s.started_at,
    exercises: s.exercises.map(({ id, plan_exercise_id, ...lift }) => {
      const e = plan_exercise_id === null ? undefined : today.get(plan_exercise_id);
      return { id, plan_exercise_id: plan_exercise_id ?? undefined, exercise: lift, target: e ? { rest_seconds: e.rest_seconds } : null, next: e?.next ?? null, last_time: e?.last_time ?? null, sets: [] };
    }),
  };
}

/** The server's cardio with these changes on top, by the time it began. */
export function shownCardio(entries: LoggedCardio[], ops: Op[]): ShownCardio[] {
  let cardio: ShownCardio[] = entries.map((c) => ({ ...c, mark: "synced" }));
  for (const o of ops) {
    if (deletes(o)) cardio = cardio.filter((c) => c.id !== deletes(o));
    if (o.kind === "cardio") cardio = [...cardio.filter((c) => c.id !== o.id && c.id !== replaces(o)), { ...(cardio.find((c) => c.id === o.id) ?? cardioAsLogged(o)), mark: markOf(o) }];
  }
  return cardio.sort((a, b) => Date.parse(a.started_at) - Date.parse(b.started_at));
}

/** The workout to show, or null. One the server has open comes before one it has not taken yet. */
export function shown(w: Workout, q: Queue): Shown | null {
  const start = q.ops.find((o) => o.kind === "start");
  const open = (w.state === "in_progress" ? w.open_session : null) ?? (start && q.session?.id === start.sid ? local(q.session, w) : null);
  if (!open) return null;
  const ops = q.ops.filter((o) => o.sid === open.id);
  const end = ops.find((o) => (o.kind === "finish" || o.kind === "abandon") && o.state !== "refused");
  const exercises = open.exercises.map((e) => {
    let sets: ShownSet[] = e.sets.map((s) => ({ ...s, mark: "synced" }));
    for (const o of ops) {
      if (o.kind === "delete") sets = sets.filter((s) => s.id !== o.set_id);
      if (o.kind !== "set" || o.body.session_exercise_id !== e.id) continue;
      const known = sets.find((s) => s.id === o.id);
      sets = [...sets.filter((s) => s.id !== o.id && s.id !== o.body.replaces_set_id), { ...(known ?? asLogged(o)), mark: markOf(o) }];
    }
    return { ...e, sets: sets.sort((a, b) => a.set_index - b.set_index) };
  });
  const cardio = shownCardio(open.cardio ?? [], ops);
  let note: Shown["session"]["note"] = open.notes ? { text: open.notes, mark: "synced" } : null;
  for (const o of ops) {
    if (o.kind === "note") note = { text: o.body.text, mark: markOf(o) };
  }
  return {
    session: { ...open, exercises, cardio, note }, starting: ops.some((o) => o.kind === "start" && o.state !== "sent"),
    closing: end ? (end.kind as "finish" | "abandon") : null,
  };
}

/** What the queue keeps of a workout: names and how each exercise is counted, never a target. */
export const kept = (s: Shown["session"]): LocalSession => ({
  id: s.id, plan_session_id: "", name: "", started_at: s.started_at,
  exercises: s.exercises.map((e) => ({ ...liftOf(e.exercise), id: e.id, plan_exercise_id: e.plan_exercise_id ?? null })),
});
export const liftOf = ({ name, load_type, load_mode, implement_count, per_side }: Lift): Lift => ({ name, load_type, load_mode, implement_count, per_side });

export const nextIndex = (sets: LoggedSet[]) => Math.max(0, ...sets.map((s) => s.set_index)) + 1;
