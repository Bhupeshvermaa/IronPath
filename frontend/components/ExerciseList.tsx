import type { ReactNode } from "react";
import type { Next } from "../lib/types";
import css from "./card.module.css";
import { CoachTag } from "./Provenance";

/** next is null when there is no target to show. sets: what is logged and its forms, only while a workout is open. */
export type Row = { id: string; name: string; next: Next | null; rest: number | null; last: string | null; sets?: ReactNode };

/** The exercises in order. Every target, reason and "last time" is the server's own sentence. */
export function ExerciseList({ rows }: { rows: Row[] }) {
  return (
    <ol className={css.exercises} aria-label="Exercises">
      {rows.map(({ id, name, next, rest, last, sets }) => {
        const swap = next?.decision === "swap"; // its words say it in full
        return (
          <li key={id} className={css.card}>
            <h3 className={css.main}>{name}</h3>
            {next && !swap && <p className={css.line}><CoachTag /> {next.text.charAt(0).toUpperCase() + next.text.slice(1)}</p>}
            {next && !swap && <p className={css.line}>{[next.effort, rest !== null && `Rest ${rest} seconds between sets.`].filter(Boolean).join(" ")}</p>}
            {next?.words.map((w) => <p key={w} className={swap ? css.line : css.note}>{w}</p>)}
            {last && <p className={css.note}>{last}</p>}
            {sets}
          </li>
        );
      })}
    </ol>
  );
}
