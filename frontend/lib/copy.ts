// The one saved copy of the server's last answers for the workout and cardio pages, for when there is no signal. Both pages read the same one, so
// one can't say "ready" while the other knows of a pause. It belongs to the sign-in on this device: session.ts removes it when that begins or ends.
// Decided 25 Dec 2026: localStorage, with the user's notes in it, because an edit without its note would lose the note.
import { COPY_KEY, readSession } from "./session";

/** at: when the server was asked. page null: only a mark that anything asked before that is out of date. */
type Copy = { user: string; at: number; page: { today: { blocked: string | null } } | null };

function read(): Copy | null {
  try {
    const c = readSession() && JSON.parse(localStorage.getItem(COPY_KEY) ?? "null");
    return typeof c?.user === "string" && Number.isFinite(c.at) ? c : null;
  } catch {
    return null;
  }
}
function write(c: Copy): boolean {
  try {
    localStorage.setItem(COPY_KEY, JSON.stringify(c));
    return true;
  } catch {
    return false;
  }
}

/** Whose sign-in this is, known without asking the server; "" when nothing is saved. */
export const copyUser = () => read()?.user ?? "";
export const readCopy = () => read();

/** Takes the copy away, and keeps any answer asked for before now from coming back as one. */
export function dropCopy(): void {
  const user = copyUser();
  try {
    localStorage.removeItem(COPY_KEY); // first: it makes room, and must go also when the mark can't be stored
  } catch {
    return; // blocked storage holds no copy
  }
  if (readSession()) write({ user, at: Date.now(), page: null });
}

/** Saves what the server said when asked at that time. A slower, older answer never replaces a newer one; what can't be saved leaves no old copy behind. */
export function saveCopy(token: string, at: number, user: string, page: NonNullable<Copy["page"]>): void {
  if (readSession()?.token !== token) return; // signed out, or someone else in, since it was asked
  const had = read();
  if (had && had.at > at && had.at <= Date.now()) return; // one from the future is from a clock that was wrong
  if (!write({ user, at, page })) dropCopy();
}

/** The server has said that training is paused, or that it refuses it for this reason: a copy that doesn't know must not be shown again. */
export function heardOfPause(code = ""): void {
  const blocked = read()?.page?.today.blocked ?? null;
  if (blocked === null || (blocked === "no_safe_exercises" && code !== blocked)) dropCopy();
}
