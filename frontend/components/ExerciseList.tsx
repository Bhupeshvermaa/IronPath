import type { Next } from "../lib/types";
import css from "./card.module.css";

/** logged: how many sets, only while a session is open. next is null when there is no target to show. */
export type Row = { id: string; name: string; next: Next | null; rest: number | null; last: string | null; logged: number | null };

/** The exercises in order. Every target, reason and "last time" is the server's own sentence. */
export function ExerciseList({ rows }: { rows: Row[] }) {
  return (
    <ol className={css.exercises} aria-label="Exercises">
      {rows.map(({ id, name, next, rest, last, logged }) => {
        const swap = next?.decision === "swap"; // its words say it in full
        return (
          <li key={id} className={css.card}>
            <h3 className={css.main}>{name}</h3>
            {logged !== null && <p className={css.line}>{logged === 0 ? "No sets" : logged === 1 ? "1 set" : `${logged} sets`} logged</p>}
            {next && !swap && <p className={css.line}>{next.text.charAt(0).toUpperCase() + next.text.slice(1)}</p>}
            {next && !swap && <p className={css.line}>{[next.effort, rest !== null && `Rest ${rest} seconds between sets.`].filter(Boolean).join(" ")}</p>}
            {next?.words.map((w) => <p key={w} className={swap ? css.line : css.note}>{w}</p>)}
            {last && <p className={css.note}>{last}</p>}
          </li>
        );
      })}
    </ol>
  );
}
