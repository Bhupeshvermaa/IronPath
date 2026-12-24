// Workout changes made on this device, saved here before they are sent, then sent one at a time in the order they were made.
// What is stored under an id is never changed: a retry sends the same content, and an edit is a new id. A change leaves the
// queue only when a page has loaded what the server stored, or when the user removes it. Decided 24 Dec 2026: localStorage.
import { ApiError, me, sendOp } from "./api";
import { copyUser } from "./copy";
import { readSession } from "./session";
import type { Lift, NoteEffect } from "./types";

export type SetBody = {
  idempotency_key: string; session_exercise_id: string; set_index: number; is_warmup: boolean; replaces_set_id?: string;
  load?: number; load_unit?: string; stack_slab?: number; reps?: number; duration_seconds?: number; rir?: number;
  pain?: { score: number; region: string; side?: string; quality?: string };
};
/** Cardio, as the server takes it (backend/app/api/cardio_routes.py). No workout_session_id: it is not part of a workout. */
export type CardioBody = {
  idempotency_key: string; workout_session_id?: string; modality: string; started_at: string; duration_min: number; distance_km?: number; incline_pct?: number;
  speed_kmh?: number; intensity?: string; pain?: SetBody["pain"]; notes?: string; replaces_id?: string;
};
export type LocalSession = { id: string; plan_session_id: string; name: string; started_at: string; exercises: (Lift & { id: string; plan_exercise_id: string | null })[] };
type What =
  | { kind: "start"; body: { id: string; idempotency_key: string; plan_session_id: string; started_at: string; exercises: { id: string; plan_exercise_id: string }[] } }
  | { kind: "set"; body: SetBody } // the op's id is the set's
  | { kind: "delete"; set_id: string }
  | { kind: "swap"; body: { id: string; exercise_id: string; replaces: string; reason: "pain" }; name: string } // name: the new exercise's
  | { kind: "cardio"; body: CardioBody } // the op's id is the entry's
  | { kind: "cardio_delete"; cardio_id: string }
  | { kind: "note"; body: { text: string } } // the workout's one note: the newest is the one that counts
  | { kind: "finish"; body: { finished_at: string; session_rpe?: number } }
  | { kind: "abandon"; body: { abandoned_at?: string } };
/** The server's own words for a pain that stops the workout, kept with the set that told it, so they are there without signal. */
export type Stop = { text: string; number: string };
/** The sid of cardio outside a workout: it has no workout, and is never sent. */
export const ALONE = "cardio";
/** sid: its workout, or ALONE. sent: the server has it, but no page has loaded it yet. code: why the server refused it. stop: it tells of a pain
 *  that stops the workout; never sent, because the server judges the pain itself. number: whom to call if its note is a warning sign; never sent.
 *  heard: its note was sent before with the entry it replaces, so what the server says to it was said then. */
export type Op = { id: string; sid: string; state: "waiting" | "sent" | "refused"; code: string; stop?: Stop; number?: string; heard?: true } & What;
export type SetOp = Extract<Op, { kind: "set" }>;
export type CardioOp = Extract<Op, { kind: "cardio" }>;
/** What the server said to a note (red, support) or to cardio logged while training is paused (notice). It comes only in the answer, so it is
 *  kept here until the user dismisses it. */
export type Said = { id: string; sid: string; level: "red" | "support" | "notice"; text: string; support: string | null; number: string };
/** session: the workout these changes belong to, so they can be named even when the server no longer shows it. finished: the last one finished here, for its summary. */
export type Queue = { session: LocalSession | null; ops: Op[]; finished: { id: string; at: string } | null;
  said: Said[]; once: string | null }; // once: the workout whose support message was shown; it is not said again for each edit. Never ALONE: there each entry's is said

const PREFIX = "ironpath.queue.";
const EMPTY: Queue = { session: null, ops: [], finished: null, said: [], once: null };
const heard = new Set<() => void>();
const tell = () => heard.forEach((run) => run());

export function subscribe(run: () => void): () => void {
  heard.add(run);
  window.addEventListener("storage", run); // another tab saved or sent something
  return () => {
    heard.delete(run);
    window.removeEventListener("storage", run);
  };
}

/** The stored text: the same text is the same queue. */
export function stored(user: string): string {
  try {
    return localStorage.getItem(PREFIX + user) ?? "";
  } catch {
    return "";
  }
}
export function parse(text: string): Queue {
  try {
    const q = JSON.parse(text || "null");
    return Array.isArray(q?.ops) ? { ...EMPTY, ...q } : EMPTY;
  } catch {
    return EMPTY;
  }
}
export const read = (user: string) => parse(stored(user));

/** False when this device could not store it: then nothing has changed. */
function write(user: string, q: Queue): boolean {
  const session = q.session && q.ops.some((o) => o.sid === q.session!.id) ? q.session : null;
  try {
    if (!q.ops.length && !q.finished && !q.said.length && !q.once) localStorage.removeItem(PREFIX + user);
    else localStorage.setItem(PREFIX + user, JSON.stringify({ ...q, session }));
  } catch {
    return false;
  }
  tell();
  return true;
}

export const isUnsent = (o: Op) => o.state !== "sent";
export const unsent = (q: Queue) => q.ops.filter(isUnsent);
export const refusedOp = (q: Queue) => q.ops.find((o) => o.state === "refused") ?? null;

export const newOp = (sid: string, what: What, id: string = crypto.randomUUID()): Op => ({ id, sid, state: "waiting", code: "", ...what });
export const newKey = () => `web-${crypto.randomUUID()}`;

/** Saves a change at the end of the line. One for a workout that keeps a refused start waiting goes before that start. */
export function add(user: string, op: Op, session?: LocalSession): boolean {
  const q = read(user);
  const at = q.ops.findIndex((o) => o.kind === "start" && o.state === "refused" && o.sid !== op.sid);
  const ops = at < 0 ? [...q.ops, op] : [...q.ops.slice(0, at), op, { ...q.ops[at], state: "waiting" as const, code: "" }, ...q.ops.slice(at + 1)];
  const held = q.session !== null && q.ops.some((o) => o.sid === q.session!.id); // one with changes left keeps its names
  const more = held && session?.id === q.session!.id ? session.exercises.filter((e) => !q.session!.exercises.some((x) => x.id === e.id)) : []; // one swapped in since
  return write(user, { ...q, session: held ? { ...q.session!, exercises: [...q.session!.exercises, ...more] } : (session ?? q.session), ops });
}

/** The entry this change takes the place of, and the one it deletes. */
export const replaces = (o: Op) => (o.kind === "set" ? o.body.replaces_set_id : o.kind === "cardio" ? o.body.replaces_id : undefined);
export const deletes = (o: Op) => (o.kind === "delete" ? o.set_id : o.kind === "cardio_delete" ? o.cardio_id : undefined);

/** A refused set or cardio entry and what was done to it here since: its edits, and whether it was deleted in the end. */
export function chain(ops: Op[], first: Op): { ids: Set<string>; last: Op; deleted: boolean } {
  const ids = new Set([first.id]);
  let last = first;
  for (const o of ops.slice(ops.indexOf(first) + 1)) {
    if (replaces(o) === last.id) {
      ids.add(o.id);
      last = o;
    } else if (deletes(o) === last.id) return { ids: ids.add(o.id), last, deleted: true };
  }
  return { ids, last, deleted: false };
}

/** Takes a refused change off this device. A start takes its whole workout with it, and so does a workout that is closed or gone. */
export function drop(user: string, op: Op, whole = op.kind === "start"): boolean {
  const q = read(user);
  const mine = q.ops.find((o) => o.id === op.id);
  if (!mine) return true;
  const { ids } = chain(q.ops, mine);
  return write(user, { ...q, ops: q.ops.filter((o) => (whole ? o.sid !== op.sid : !ids.has(o.id))) });
}

/** Puts a corrected set or cardio entry where the refused one was, under a new id. */
export function fix(user: string, op: SetOp, body: SetBody, stop?: Stop): boolean;
export function fix(user: string, op: CardioOp, body: CardioBody, stop?: Stop): boolean;
export function fix(user: string, op: SetOp | CardioOp, body: SetBody | CardioBody, stop?: Stop): boolean {
  const q = read(user);
  const mine = q.ops.find((o) => o.id === op.id);
  if (!mine) return false;
  const { ids } = chain(q.ops, mine);
  return write(user, { ...q, ops: q.ops.flatMap((o) => (o === mine ? [{ ...newOp(op.sid, { kind: op.kind, body } as What), stop, number: op.number }] : ids.has(o.id) ? [] : [o])) });
}

/** The refused change goes again, exactly as it is. */
export function again(user: string, op: Op): boolean {
  const q = read(user);
  return write(user, { ...q, ops: q.ops.map((o) => (o.id === op.id ? { ...o, state: "waiting", code: "" } : o)) });
}

/** A page now shows what the server stored: these need not be kept here any more. */
export function forget(user: string, ids: string[]): void {
  const q = read(user);
  if (q.ops.some((o) => ids.includes(o.id))) write(user, { ...q, ops: q.ops.filter((o) => isUnsent(o) || !ids.includes(o.id)) });
}
export function forgetFinished(user: string): void {
  const q = read(user);
  if (q.finished || q.once) write(user, { ...q, finished: null, once: null });
}
/** The user has read it. */
export function dismiss(user: string, id: string): void {
  const q = read(user);
  if (q.said.some((m) => m.id === id)) write(user, { ...q, said: q.said.filter((m) => m.id !== id) });
}

// ---------- sending ----------
const owners = new Map<string, string>(); // whose a sign-in is; it never changes
/** The signed-in user, also without signal when the workout is saved here; undefined when nobody has said yet. */
const signedIn = () => owners.get(readSession()?.token ?? "") ?? (copyUser() || undefined);
export async function owner(token: string): Promise<string> {
  const known = owners.get(token);
  if (known) return known;
  const { user_id } = await me(token);
  owners.set(token, user_id);
  return user_id;
}
export function remember(token: string, user: string): void {
  if (owners.get(token) === user) return;
  owners.set(token, user);
  tell(); // now it is known whose messages may be shown
}

/** Changes not sent yet: the signed-in user's or, while the server has not said who that is, anyone's on this device. */
export function countUnsent(): { n: number; refused: boolean; stop: Stop | null } {
  let ops: Op[] = [];
  try {
    const mine = signedIn();
    const keys = mine ? [PREFIX + mine] : Object.keys(localStorage).filter((k) => k.startsWith(PREFIX));
    ops = keys.flatMap((k) => unsent(parse(localStorage.getItem(k) ?? "")));
  } catch {
    // blocked storage: nothing is stored
  }
  return { n: ops.length, refused: ops.some((o) => o.state === "refused"), stop: ops.find((o) => o.stop)?.stop ?? null };
}

/** What the server said to a note of the signed-in user, for any page. Another person's on this device is never shown. */
export function messages(): { user: string; said: Said[] } {
  const user = signedIn();
  return user ? { user, said: read(user).said.filter((m) => m.level !== "notice") } : { user: "", said: [] };
}
/** Something said is kept here, but the server has not told yet who is signed in. */
function unclaimed(): boolean {
  if (owners.has(readSession()?.token ?? "")) return false;
  try {
    return Object.keys(localStorage).some((k) => k.startsWith(PREFIX) && parse(localStorage.getItem(k) ?? "").said.length > 0);
  } catch {
    return false;
  }
}

let silent = false; // the last try got no answer
let fails = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
let running = false;
let more = false;
let onEnded: ((e: unknown, token: string) => boolean) | null = null;
export const noAnswer = () => silent;

function post(token: string, op: Op): Promise<unknown> {
  switch (op.kind) {
    case "start": return sendOp(token, "POST", "", op.body);
    case "set": return sendOp(token, "PUT", `/${op.sid}/sets/${op.id}`, op.body);
    case "swap": return sendOp(token, "POST", `/${op.sid}/exercises`, op.body);
    case "delete": return sendOp(token, "DELETE", `/${op.sid}/sets/${op.set_id}`);
    case "cardio": return sendOp(token, "PUT", `/cardio/${op.id}`, op.body);
    case "cardio_delete": return sendOp(token, "DELETE", `/cardio/${op.cardio_id}`);
    case "note": return sendOp(token, "PUT", `/${op.sid}/notes`, op.body);
    default: return sendOp(token, "POST", `/${op.sid}/${op.kind}`, op.body);
  }
}

/** What the answer says to the user. A note's own answer is its effect; a cardio entry's holds it. */
function heardIn(op: Op, answer: unknown): Said[] {
  if (op.kind !== "note" && op.kind !== "cardio") return [];
  const got = answer as { note_effect?: Partial<NoteEffect>; notice?: unknown } | null;
  const effect = op.kind === "note" ? (answer as Partial<NoteEffect> | null) : op.heard ? null : got?.note_effect;
  const word = (x: unknown) => (typeof x === "string" && x ? x : null);
  const own = { sid: op.sid, number: op.number ?? "" };
  const out: Said[] = [];
  const text = word(effect?.text);
  if (text) out.push({ ...own, id: op.id, level: effect?.level === "red" ? "red" : "support", text, support: word(effect?.support) });
  const notice = op.kind === "cardio" ? word(got?.notice) : null;
  if (notice && out[0]?.level !== "red") out.push({ ...own, id: `${op.id}-notice`, level: "notice", text: notice, support: null });
  return out;
}

function sent(user: string, op: Op, answer: unknown): boolean {
  const q = read(user);
  const news = heardIn(op, answer).filter((m) => m.level !== "support" || q.once !== m.sid);
  const said = [...q.said.filter((m) => !news.some((n) => n.level === m.level)), ...news]; // the newest of each kind
  const once = news.find((m) => m.support && m.sid !== ALONE)?.sid ?? q.once;
  const finished = op.kind === "finish" ? { id: op.sid, at: op.body.finished_at } : q.finished;
  return write(user, { ...q, finished, said, once, ops: q.ops.map((o) => (o.id === op.id ? { ...o, state: "sent", code: "" } : o)) });
}

function refuse(user: string, op: Op, code: string): boolean {
  const q = read(user);
  const mine = q.ops.find((o) => o.id === op.id);
  if (!mine) return true;
  const { ids, deleted } = chain(q.ops, mine);
  // A pain that stops the workout is never dropped unseen, nor is a note: only the server can tell whether it holds a warning sign.
  const red = q.ops.some((o) => ids.has(o.id) && (o.stop || (o.kind === "cardio" && o.body.notes)));
  if ((mine.kind === "set" || mine.kind === "cardio") && deleted && !red && code !== "session_closed" && code !== "session_unknown") {
    // The user has deleted it since, so there is nothing to ask. A set it was to replace is the one to delete.
    const old = code.startsWith("replaces_") ? undefined : replaces(mine);
    const instead = (id: string) => newOp(op.sid, mine.kind === "set" ? { kind: "delete", set_id: id } : { kind: "cardio_delete", cardio_id: id });
    return write(user, { ...q, ops: q.ops.flatMap((o) => (o === mine && old ? [instead(old)] : ids.has(o.id) ? [] : [o])) });
  }
  return write(user, { ...q, ops: q.ops.map((o) => (o === mine ? { ...o, state: "refused", code } : o)) });
}

function lost(): void {
  silent = true;
  clearTimeout(timer);
  timer = setTimeout(() => void sync(), Math.min(60_000, 2000 * 2 ** fails++));
  tell();
}

async function drain(): Promise<void> {
  for (;;) {
    const token = readSession()?.token;
    if (!token) return;
    if (countUnsent().n === 0 && !unclaimed()) break;
    let user = "";
    let op: Op | undefined;
    let answer: unknown;
    try {
      const unknown = !owners.has(token);
      user = await owner(token);
      if (unknown) tell(); // now it is known whose messages may be shown
      op = unsent(read(user))[0];
      if (!op || op.state === "refused") break; // the first refused one holds back all after it
      answer = await post(token, op);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : 0;
      if (status === 401) return void onEnded?.(e, token); // everything stays here until the same person signs in again
      const noKey = e instanceof ApiError && e.code === "notes_unavailable"; // a 503 that trying again won't change
      if (!op || status === 0 || status === 408 || status === 429 || (status >= 500 && !noKey)) return lost();
      if (!(deletes(op) && status === 404)) { // 404: there is no such entry, which is what was wanted
        if (!refuse(user, op, (e as ApiError).code)) return lost();
        continue;
      }
    }
    if (!sent(user, op, answer)) return lost();
    fails = 0;
  }
  fails = 0;
  if (silent) {
    silent = false;
    tell();
  }
}

/** Sends what is waiting. Only one tab sends at a time, and only one change. */
export async function sync(ended?: (e: unknown, token: string) => boolean): Promise<void> {
  if (ended) onEnded = ended;
  if (running) {
    more = true;
    return;
  }
  running = true;
  clearTimeout(timer);
  try {
    do {
      more = false;
      await (navigator.locks ? navigator.locks.request("ironpath.queue", drain) : drain());
    } while (more);
  } finally {
    running = false;
  }
}
export function stopSync(): void {
  clearTimeout(timer);
  onEnded = null;
}
