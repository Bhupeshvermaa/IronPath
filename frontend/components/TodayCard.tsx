import Link from "next/link";
import type { Today } from "../lib/types";
import css from "./card.module.css";
import { DOCTOR_ENDS, DoctorLink } from "./DoctorLink";
import { CoachTag } from "./Provenance";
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
 *  here: on the coach's own page, which needs no link to itself. On Today a hold has that link in the safety card above.
 *  raised: the dark card of the Today screen. Its weight plate waits until the server sends the week's sessions: nothing is drawn or counted for it. */
export function TodayCard({ today, href, here = false, raised = false }: { today: Pick<Today, "state" | "blocked" | "planned" | "notes">; href?: string; here?: boolean; raised?: boolean }) {
  const { state, blocked, planned, notes } = today;
  if (!isKnown(today)) return <UpdateNeeded title={TITLE} />;
  const session = blocked === null ? planned : null; // a blocked day never shows a session, whatever came with it
  const size = session && [
    session.est_minutes !== null && `${session.est_minutes} min`,
    `${session.exercise_count} ${session.exercise_count === 1 ? "exercise" : "exercises"}`,
  ].filter(Boolean).join(", ");
  const main = state === "ready" ? session!.name : (HEADLINE[state] ?? BLOCKED[state]);
  const line = session && (state === "ready" ? size : `${session.name}: ${size}`);
  const paused = blocked !== null && state !== blocked && BLOCKED[blocked];
  const setup = state === "not_started"; // the server's note says to start a plan: here that is a link
  const doctor = !here && blocked !== null && DOCTOR_ENDS.includes(blocked) && !(href && blocked === "on_hold");
  const now = blocked === null && (state === "ready" || state === "in_progress");
  const leads = state === "ready" || state === "in_progress" ? "See the exercises" : state === "done" ? "See the summary" : "Open workout";
  if (raised) {
    return (
      <section className={`dark ${css.raised}`} aria-label={TITLE}>
        <h2>{main}</h2>
        {line && <p className={css.size}><CoachTag /><span>{line}</span></p>}
        {paused && <p>{paused}</p>}
        {!setup && notes.map((n) => <p key={n} className={css.soft}>{n}</p>)}
        {doctor && <div><DoctorLink /></div>}
        {setup && <Link className={`${css.button} ${css.go}`} href="/setup">Set up your plan</Link>}
        {href && <Link className={now ? `${css.button} ${css.go}` : css.button} href={href}>{leads}</Link>}
      </section>
    );
  }
  return (
    <section className={css.card} aria-label={TITLE}>
      <h2>{TITLE}</h2>
      <p className={css.main}>{main}</p>
      {line && <p className={css.line}>{line}</p>}
      {paused && <p className={css.line}>{paused}</p>}
      {setup ? <div><Link className={css.open} href="/setup">Set up your plan</Link></div> : notes.map((n) => (
        <p key={n} className={css.note}>{n}</p>
      ))}
      {doctor && <div><DoctorLink /></div>}
      {href && <Link className={css.open} href={href}>{leads}</Link>}
    </section>
  );
}
