import Link from "next/link";
import type { Today } from "../lib/types";
import css from "./card.module.css";
import { DOCTOR_ENDS, DoctorLink } from "./DoctorLink";
import { UpdateNeeded } from "./UpdateNeeded";

const TITLE = "Today's session";
const HEADLINE: Record<string, string> = {
  in_progress: "Workout in progress",
  done: "Workout done for today",
  rest_day: "Rest day",
  not_started: "No plan started yet",
};
export const BLOCKED: Record<string, string> = {
  on_hold: "Training is paused",
  clearance_pending: "Waiting for a doctor's OK",
  pregnancy: "No training plan right now",
  no_safe_exercises: "No safe exercises to suggest",
};

/** False for a day this version does not know: then nothing of it is shown. */
export function isKnown({ state, blocked, planned }: Pick<Today, "state" | "blocked"> & { planned: unknown }): boolean {
  const known = state === "ready" ? planned !== null && blocked === null : Object.hasOwn(HEADLINE, state) || state === blocked;
  return known && (blocked === null || Object.hasOwn(BLOCKED, blocked));
}

/** href: the workout page. It is linked on every day, because cardio is logged from there also when there is no session.
 *  here: on the coach's own page, which needs no link to itself. On Today a hold has that link in the safety card above. */
export function TodayCard({ today, href, here = false }: { today: Pick<Today, "state" | "blocked" | "planned" | "notes">; href?: string; here?: boolean }) {
  const { state, blocked, planned, notes } = today;
  if (!isKnown(today)) return <UpdateNeeded title={TITLE} />;
  const session = blocked === null ? planned : null; // a blocked day never shows a session, whatever came with it
  const size = session && [
    session.est_minutes !== null && `${session.est_minutes} min`,
    `${session.exercise_count} ${session.exercise_count === 1 ? "exercise" : "exercises"}`,
  ].filter(Boolean).join(", ");
  return (
    <section className={css.card} aria-label={TITLE}>
      <h2>{TITLE}</h2>
      <p className={css.main}>{state === "ready" ? session!.name : (HEADLINE[state] ?? BLOCKED[state])}</p>
      {session && <p className={css.line}>{state === "ready" ? size : `${session.name}: ${size}`}</p>}
      {blocked !== null && state !== blocked && <p className={css.line}>{BLOCKED[blocked]}</p>}
      {/* The server's note says to start a plan, which can't be done here before the onboarding slices. */}
      {(state === "not_started" ? ["Setting up your plan isn't in the app yet."] : notes).map((n) => (
        <p key={n} className={css.note}>{n}</p>
      ))}
      {!here && blocked !== null && DOCTOR_ENDS.includes(blocked) && !(href && blocked === "on_hold") && <div><DoctorLink /></div>}
      {href && (state === "ready" || state === "in_progress") && <Link className={css.open} href={href}>See the exercises</Link>}
      {href && state === "done" && <Link className={css.open} href={href}>See the summary</Link>}
      {href && !["ready", "in_progress", "done"].includes(state) && <Link className={css.open} href={href}>Open workout</Link>}
    </section>
  );
}
