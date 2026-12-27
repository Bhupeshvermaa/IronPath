// Sleep and weight: what is typed, checked, and the exact request. The limits come from the server, never from here.
import { localAt, momentOf } from "./day";
import type { Answers, BodyRequest, Feeling, Night, Weight } from "./types";

/** The kinds in the order they are asked. The user always chooses: a kind is never guessed from the clock. */
export const KINDS: [string, string][] = [
  ["morning_fasted", "Morning, before food"], ["post_workout", "After a workout"], ["evening", "Evening"], ["unspecified", "Other"],
];
const NAMES: Record<string, string> = { morning_fasted: "Morning weight", post_workout: "Post-workout weight", evening: "Evening weight" };
export const weightName = (series: string) => (Object.hasOwn(NAMES, series) ? NAMES[series] : "Weight");
export const amount = (n: number) => n.toLocaleString("en-IN", { maximumFractionDigits: 2 });
export const hours = (n: number) => `${amount(n)} ${n === 1 ? "hour" : "hours"}`;

/** The number typed, or what is wrong with it. decimals: how many the server keeps, so nothing is rounded unseen. */
export function readNumber(typed: string, [low, high]: [number, number], unit: string, decimals: 1 | 2): number | string {
  const said = typed.trim().replace(",", ".");
  if (!/^\d+(\.\d+)?$/.test(said)) return `Use a number, like ${unit === "kg" ? "71.4" : unit === "cm" ? "163" : "7.5"}.`;
  if ((said.split(".")[1] ?? "").length > decimals) return `Use at most ${decimals} decimal${decimals === 1 ? "" : "s"}.`;
  const n = Number(said);
  return n < low || n > high ? `Use ${amount(low)} to ${amount(high)} ${unit}.` : n;
}

export const sleepRequest = (n: number, date: string, old: Pick<Night, "id"> | null): BodyRequest =>
  ({ id: crypto.randomUUID(), what: "sleep", body: { hours: n, date, ...(old && { replaces_id: old.id }) } });

/** An edit that leaves the clock alone keeps the exact moment, seconds included. */
export function weightRequest(kg: number, series: string, day: string, time: string, tz: string, old: Weight | null): BodyRequest {
  const same = old && localAt(new Date(old.measured_at), tz).time === time;
  return {
    id: crypto.randomUUID(), what: "weight",
    body: { kg, series, measured_at: same ? old.measured_at : momentOf(day, time, tz).toISOString(), ...(old && { replaces_id: old.id }) },
  };
}

/** Only what differs from what is already told, so nothing told in the meantime is overwritten; null when nothing does. */
export function feelingRequest(picked: Partial<Answers>, told: Feeling, date: string): BodyRequest | null {
  const changed = Object.entries(picked).filter(([k, v]) => told[k as keyof Answers]?.value !== v);
  return changed.length ? { id: crypto.randomUUID(), what: "feeling", body: { date, ...Object.fromEntries(changed) } } : null;
}

/** The same entry under a new id, in place of the one already logged. */
export const inPlaceOf = (r: BodyRequest, id: string): BodyRequest =>
  ({ ...r, id: crypto.randomUUID(), body: { ...r.body, replaces_id: id } }) as BodyRequest;
