import { cardioWords } from "../lib/cardio";
import type { Finished } from "../lib/types";
import css from "./card.module.css";
import { CoachTag } from "./Provenance";

const count = (n: number, one: string) => `${n.toLocaleString("en-IN", { maximumFractionDigits: 1 })} ${one}${n === 1 ? "" : "s"}`;

/** What was done and the coach's targets for next time, as the server stored them. While training is blocked it sends no targets. */
export function WorkoutSummary({ done }: { done: Finished }) {
  const r = done.review?.value;
  const rows = r ? r.exercises.map((e) => ({ name: e.name, did: e.sets_done, of: e.sets_planned, next: e.next }))
    : done.exercises.filter((e) => e.sets.length).map((e) => ({ name: e.exercise.name, did: e.sets.length, of: null, next: null }));
  const slabs = r?.exercises.some((e) => e.slab_sets > 0);
  return (
    <section className={css.card} aria-label="Workout summary">
      <h2>Workout summary</h2>
      {r && <p className={css.main}>{[(r.sets > 0 || !r.cardio_minutes) && count(r.sets, "set"), r.cardio_minutes > 0 && `${count(r.cardio_minutes, "minute")} of cardio`].filter(Boolean).join(", ")}</p>}
      {r && r.volume_kg > 0 && <p className={css.line}>{count(r.volume_kg, "kg").replace(/s$/, "")} lifted in total (weight times reps){slabs && ", without the sets marked in slabs"}</p>}
      {typeof done.session_rpe === "number" && <p className={css.line}>Effort: {done.session_rpe} out of 10</p>}
      {r?.words.map((w) => <p key={w} className={css.note}>{w}</p>)}
      <ul className={css.list}>
        {rows.map(({ name, did, of, next }, i) => (
          <li key={i}>
            <p><strong>{name}</strong>: {of === null ? count(did, "set") : `${did} of ${count(of, "set")}`}</p>
            {next && <p className={css.mark}>{next.decision === "swap" ? next.words.join(" ") : <><CoachTag /> {`Next time: ${next.text}`}</>}</p>}
          </li>
        ))}
        {done.cardio?.map((c) => <li key={c.id}>{cardioWords({ modality: c.modality, duration_min: c.duration_min, intensity: c.intensity })}</li>)}
      </ul>
    </section>
  );
}
