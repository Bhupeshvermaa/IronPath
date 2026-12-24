// Workout changes made on this device, saved here before they are sent, then sent one at a time in the order they were made.
// What is stored under an id is never changed: a retry sends the same content, and an edit is a new id. A change leaves the
// queue only when a page has loaded what the server stored, or when the user removes it. Decided 24 Dec 2026: localStorage.
import { ApiError, me, sendOp } from "./api";
import { readSession } from "./session";
import type { Lift } from "./types";

export type SetBody = {
  idempotency_key: string; session_exercise_id: string; set_index: number; is_warmup: boolean; replaces_set_id?: string;
  load?: number; load_unit?: string; stack_slab?: number; reps?: number; duration_seconds?: number; rir?: number;
  pain?: { score: number; region: string; side?: string; quality?: string };
};
export type LocalSession = { id: string; plan_session_id: string; name: string; started_at: string; exercises: (Lift & { id: string; plan_exercise_id: string | null })[] };
type What =
  | { kind: "start"; body: { id: string; idempotency_key: string; plan_session_id: string; started_at: string; exercises: { id: string; plan_exercise_id: string }[] } }
  | { kind: "set"; body: SetBody } // the op's id is the set's
  | { kind: "delete"; set_id: string }
  | { kind: "swap"; body: { id: string; exercise_id: string; replaces: string; reason: "pain" }; name: string } // name: the new exercise's
  | { kind: "finish"; body: { finished_at: string } }
  | { kind: "abandon"; body: { abandoned_at?: string } };
/** The server's own words for a pain that stops the workout, kept with the set that told it, so they are there without signal. */
export type Stop = { text: string; number: string };
/** sid: its workout. sent: the server has it, but no page has loaded it yet. code: why the server refused it. stop: it tells of a pain
 *  that stops the workout; never sent, because the server judges the pain itself. */
export type Op = { id: string; sid: string; state: "waiting" | "sent" | "refused"; code: string; stop?: Stop } & What;
export type SetOp = Extract<Op, { kind: "set" }>;
/** session: the workout these changes belong to, so they can be named even when the server no longer shows it. finished: the last one finished here, for its summary. */
export type Queue = { session: LocalSession | null; ops: Op[]; finished: { id: string; at: string } | null };

const PREFIX = "ironpath.queue.";
const EMPTY: Queue = { session: null, ops: [], finished: null };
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
    if (!q.ops.length && !q.finished) localStorage.removeItem(PREFIX + user);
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

/** A refused set and what was done to it here since: its edits, and whether it was deleted in the end. */
export function chain(ops: Op[], first: Op): { ids: Set<string>; last: Op; deleted: boolean } {
  const ids = new Set([first.id]);
  let last = first;
  for (const o of ops.slice(ops.indexOf(first) + 1)) {
    if (o.kind === "set" && o.body.replaces_set_id === last.id) {
      ids.add(o.id);
      last = o;
    } else if (o.kind === "delete" && o.set_id === last.id) return { ids: ids.add(o.id), last, deleted: true };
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

/** Puts a corrected set where the refused one was, under a new id. */
export function fix(user: string, op: SetOp, body: SetBody, stop?: Stop): boolean {
  const q = read(user);
  const mine = q.ops.find((o) => o.id === op.id);
  if (!mine) return false;
  const { ids } = chain(q.ops, mine);
  return write(user, { ...q, ops: q.ops.flatMap((o) => (o === mine ? [{ ...newOp(op.sid, { kind: "set", body }), stop }] : ids.has(o.id) ? [] : [o])) });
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
  if (q.finished) write(user, { ...q, finished: null });
}

// ---------- sending ----------
const owners = new Map<string, string>(); // whose a sign-in is; it never changes
export async function owner(token: string): Promise<string> {
  const known = owners.get(token);
  if (known) return known;
  const { user_id } = await me(token);
  owners.set(token, user_id);
  return user_id;
}
export const remember = (token: string, user: string) => void owners.set(token, user);

/** Changes not sent yet: the signed-in user's or, while the server has not said who that is, anyone's on this device. */
export function countUnsent(): { n: number; refused: boolean; stop: Stop | null } {
  let ops: Op[] = [];
  try {
    const mine = owners.get(readSession()?.token ?? "");
    const keys = mine ? [PREFIX + mine] : Object.keys(localStorage).filter((k) => k.startsWith(PREFIX));
    ops = keys.flatMap((k) => unsent(parse(localStorage.getItem(k) ?? "")));
  } catch {
    // blocked storage: nothing is stored
  }
  return { n: ops.length, refused: ops.some((o) => o.state === "refused"), stop: ops.find((o) => o.stop)?.stop ?? null };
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
    default: return sendOp(token, "POST", `/${op.sid}/${op.kind}`, op.body);
  }
}

function sent(user: string, op: Op): boolean {
  const q = read(user);
  const finished = op.kind === "finish" ? { id: op.sid, at: op.body.finished_at } : q.finished;
  return write(user, { ...q, finished, ops: q.ops.map((o) => (o.id === op.id ? { ...o, state: "sent", code: "" } : o)) });
}

function refuse(user: string, op: Op, code: string): boolean {
  const q = read(user);
  const mine = q.ops.find((o) => o.id === op.id);
  if (!mine) return true;
  const { ids, deleted } = chain(q.ops, mine);
  const red = q.ops.some((o) => ids.has(o.id) && o.stop); // a pain that stops the workout is never dropped unseen
  if (mine.kind === "set" && deleted && !red && code !== "session_closed" && code !== "session_unknown") {
    // The user has deleted it since, so there is nothing to ask. A set it was to replace is the one to delete.
    const old = code.startsWith("replaces_") ? undefined : mine.body.replaces_set_id;
    return write(user, { ...q, ops: q.ops.flatMap((o) => (o === mine && old ? [newOp(op.sid, { kind: "delete", set_id: old })] : ids.has(o.id) ? [] : [o])) });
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
    if (countUnsent().n === 0) break;
    let user = "";
    let op: Op | undefined;
    try {
      user = await owner(token);
      op = unsent(read(user))[0];
      if (!op || op.state === "refused") break; // the first refused one holds back all after it
      await post(token, op);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : 0;
      if (status === 401) return void onEnded?.(e, token); // everything stays here until the same person signs in again
      if (!op || status === 0 || status === 408 || status === 429 || status >= 500) return lost();
      if (!(op.kind === "delete" && status === 404)) { // 404: there is no such set, which is what was wanted
        if (!refuse(user, op, (e as ApiError).code)) return lost();
        continue;
      }
    }
    if (!sent(user, op)) return lost();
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
