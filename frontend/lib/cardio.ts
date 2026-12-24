// Cardio, in a workout or on its own: what is typed, checked, and said. Minutes only: never steps or a calorie figure.
import { localAt, momentOf } from "./day";
import { ALONE, type CardioBody, type CardioOp, newKey } from "./queue";
import { count, number, painOf, painProblem, painSaid, readPain, said, type TypedPain } from "./sets";
import type { LoggedCardio } from "./types";

type Detail = "distance" | "incline" | "speed";
export const ACTIVITIES: [value: string, name: string, details: Detail[]][] = [
  ["walk", "Walk", ["distance", "speed"]], ["incline_walk", "Incline walk", ["distance", "incline", "speed"]], ["run", "Run", ["distance", "incline", "speed"]],
  ["cycle", "Bike ride", ["distance", "speed"]], ["swim", "Swim", ["distance"]], ["cross_trainer", "Cross trainer", ["distance"]], ["stair", "Stairs", []], ["other", "Other", ["distance"]],
];
export const EFFORTS = [["easy", "Easy"], ["moderate", "Moderate"], ["hard", "Hard"]];
/** The server's own limits (0030 and CardioIn): it checks them again. */
const MAX_MINUTES = 600;
const OLDEST_MS = 7 * 86_400_000;
export const FIELDS: Record<Detail, { label: string; unit: string; low: number; high: number; decimals: number }> = {
  distance: { label: "Distance (km)", unit: "km", low: 0.01, high: 300, decimals: 2 },
  incline: { label: "Incline (%)", unit: "%", low: 0, high: 40, decimals: 1 },
  speed: { label: "Speed (km/h)", unit: "km/h", low: 0.1, high: 60, decimals: 1 },
};
export const detailsOf = (activity: string) => ACTIVITIES.find(([value]) => value === activity)?.[2] ?? [];
export const nameOf = (activity: string) => ACTIVITIES.find(([value]) => value === activity)?.[1] ?? "Cardio";

/** started: the day and time on a clock where the user lives, "2026-12-24T18:30". pain: null while nothing hurt. */
export type TypedCardio = {
  activity: string; minutes: string; started: string; effort: string; distance: string; incline: string; speed: string; pain: TypedPain | null; note: string;
};
export const NO_CARDIO: TypedCardio = { activity: "", minutes: "", started: "", effort: "", distance: "", incline: "", speed: "", pain: null, note: "" };

const minutesOf = (text: string) => number(text, 1, MAX_MINUTES, "minutes");
const wallClock = (at: Date, tz: string) => { const { day, time } = localAt(at, tz); return `${day}T${time}`; };
/** The start time to offer: now, less the minutes. It is shown, and the user can change it. */
export function startFor(minutes: string, now: Date, tz: string): string {
  const n = minutesOf(minutes);
  return typeof n === "string" ? "" : wallClock(new Date(now.getTime() - n * 60_000), tz);
}

export type CardioSaid = Omit<CardioBody, "idempotency_key" | "workout_session_id" | "replaces_id">;
/** What the entry says, ready to send, or what is wrong with it. old: the entry being edited, whose exact start stays unless it is changed. */
export function readCardio(t: TypedCardio, now: Date, tz: string, old?: LoggedCardio): CardioSaid | string {
  if (!t.activity) return "Choose the activity.";
  const minutes = minutesOf(t.minutes);
  if (typeof minutes === "string") return minutes;
  const [day, time] = t.started.split("T");
  if (!day || !time) return "Add the day and time you started.";
  const same = old && wallClock(new Date(old.started_at), tz) === t.started;
  const started = same ? new Date(old.started_at) : momentOf(day, time, tz);
  if (started > now) return "That start time hasn't come yet.";
  if (now.getTime() - started.getTime() > OLDEST_MS) return "That was more than 7 days ago, so it can't be saved.";
  const more: Partial<Record<Detail, number>> = {};
  for (const d of detailsOf(t.activity)) {
    if (!t[d].trim()) continue;
    const { label, low, high, decimals } = FIELDS[d];
    const n = number(t[d], low, high, label.split(" ")[0].toLowerCase(), decimals);
    if (typeof n === "string") return n;
    more[d] = n;
  }
  const wrong = painProblem(t.pain);
  if (wrong) return wrong;
  const note = t.note.trim();
  return {
    modality: t.activity, started_at: same ? old.started_at : started.toISOString(), duration_min: minutes,
    ...(more.distance !== undefined && { distance_km: more.distance }), ...(more.incline !== undefined && { incline_pct: more.incline }),
    ...(more.speed !== undefined && { speed_kmh: more.speed }), ...(t.effort && { intensity: t.effort }), ...(t.pain && { pain: readPain(t.pain) }), ...(note && { notes: note }),
  };
}

/** Always under a new key: an entry that was sent is never changed in place. */
export const cardioBody = (said: CardioSaid, sid: string, replaces?: string): CardioBody =>
  ({ idempotency_key: newKey(), ...(sid !== ALONE && { workout_session_id: sid }), ...said, ...(replaces && { replaces_id: replaces }) });

/** An entry back in the form. Its pain and note come too: an edit must send them again, or the server would take them away. */
export const typedCardio = (c: LoggedCardio, tz: string): TypedCardio => ({
  activity: c.modality, minutes: String(c.duration_min), started: wallClock(new Date(c.started_at), tz), effort: c.intensity ?? "",
  distance: String(c.distance_km ?? ""), incline: String(c.incline_pct ?? ""), speed: String(c.speed_kmh ?? ""), pain: painOf(c), note: c.notes ?? "",
});

export const cardioAsLogged = ({ id, body: b }: CardioOp): LoggedCardio => ({
  id, modality: b.modality, started_at: b.started_at, duration_min: b.duration_min, distance_km: b.distance_km ?? null, incline_pct: b.incline_pct ?? null,
  speed_kmh: b.speed_kmh ?? null, intensity: b.intensity ?? null, notes: b.notes ?? null, pain: painSaid(b.pain),
});

type Row = Pick<LoggedCardio, "modality" | "duration_min" | "intensity"> & Partial<LoggedCardio>;
/** "Walk: 20 minutes, easy, 1.5 km". A note is only mentioned: its words are shown in its own form alone. */
export function cardioWords(c: Row): string {
  const facts = [count(c.duration_min, "minute"), c.intensity, c.distance_km != null && `${said(c.distance_km)} km`, c.incline_pct != null && `${said(c.incline_pct)}% incline`,
    c.speed_kmh != null && `${said(c.speed_kmh)} km/h`, c.pain && `${c.pain.region} pain ${c.pain.score} out of 10`, c.notes && "with a note"];
  return `${nameOf(c.modality)}: ${facts.filter(Boolean).join(", ")}`;
}
