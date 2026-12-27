import { setsWords, type Training, WEEKDAYS } from "../lib/plan";
import { CoachTag } from "./Provenance";
import css from "./StartingPoint.module.css";

/** The training week as the server made it. A day opens to show its exercises; what was left out is said in the server's words. */
export function PlanWeek({ plan, left_out, notes }: { plan: NonNullable<Training["plan"]>; left_out: Training["left_out"]; notes: string[] }) {
  const { rationale, sessions } = plan.value;
  return (
    <section className={css.week} aria-label="Your training week">
      <div className={css.head}><CoachTag /><h3>Your training week</h3></div>
      <p>{rationale}</p>
      <div>
        {sessions.map((s) => (
          <details key={s.id}>
            <summary><span className={css.day}>{WEEKDAYS[s.day_of_week - 1]}</span><span><strong>{s.name}</strong> <span className={css.muted}>{s.est_minutes} min</span></span></summary>
            <ul>{s.exercises.map((e) => <li key={e.exercise_id}><strong>{e.name}</strong><br />{setsWords(e)}</li>)}</ul>
          </details>
        ))}
      </div>
      {[...left_out.map((l) => l.text), ...notes].map((n) => <p key={n} className={css.muted}>{n}</p>)}
      <p className={css.muted}>There are no weights in the plan yet. You choose them the first time you do each exercise.</p>
    </section>
  );
}
