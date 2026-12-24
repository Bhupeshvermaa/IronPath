import { cardioWeek, finished, isFinished, isWeek, isWorkout, me, UnreadableAnswer, workout } from "./api";
import { dropCopy, readCopy, saveCopy } from "./copy";
import { localAt } from "./day";
import { read as readQueue, remember } from "./queue";
import type { Finished, LoggedCardio, Workout } from "./types";

/** What the workout and cardio pages show. entries: the cardio of the last 7 days. sent: the changes the server already had when this was read, so
 *  this device needs them no longer. */
export type WorkoutDay = { user: string; tz: string; today: Workout; entries: LoggedCardio[]; summary: Finished | null; sent: string[] };

/** Asks the server for all of it, and saves it on this device before any change is forgotten there. */
export async function readDay(token: string): Promise<WorkoutDay> {
  const at = Date.now();
  try {
    const { user_id: user, timezone: tz } = await me(token);
    remember(token, user);
    const sent = readQueue(user).ops.filter((o) => o.state === "sent").map((o) => o.id);
    const [today, entries] = await Promise.all([workout(token), cardioWeek(token)]);
    // The last one finished here today, also when it was started yesterday; else the last one started and finished today.
    const here = readQueue(user).finished;
    const id = here && localAt(new Date(here.at), tz).day === today.local_date ? here.id : today.today_sessions.filter((s) => s.status === "completed").at(-1)?.id;
    const day = { user, tz, today, entries, sent, summary: id ? await finished(token, id) : null };
    saveCopy(token, at, user, day);
    return day;
  } catch (e) {
    if (e instanceof UnreadableAnswer) dropCopy(); // it may be a pause this version doesn't know
    throw e;
  }
}

/** The saved copy, checked like an answer: another version of the app may have saved it. */
export function savedDay(): { data: WorkoutDay; at: Date } | null {
  const c = readCopy();
  const p = c?.page as Partial<WorkoutDay> | null | undefined;
  if (!c || !p || p.user !== c.user || typeof p.tz !== "string" || !Array.isArray(p.sent) || !isWorkout(p.today) || !isWeek(p.entries)
    || !(p.summary === null || isFinished(p.summary))) return null;
  return { data: p as WorkoutDay, at: new Date(c.at) };
}
