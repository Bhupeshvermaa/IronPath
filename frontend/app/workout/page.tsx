"use client";

import { ExerciseList, type Row } from "../../components/ExerciseList";
import { Shell } from "../../components/Shell";
import { isKnown, TodayCard } from "../../components/TodayCard";
import { workout } from "../../lib/api";
import type { Workout } from "../../lib/types";
import { useServer } from "../../lib/useServer";
import css from "../page.module.css";

/** What may be shown of today. While training is blocked, an open session keeps only its names and logged sets. */
function rowsOf({ state, blocked, planned, open_session: open }: Workout): Row[] {
  if (!isKnown({ state, blocked, planned })) return [];
  if (state === "ready") {
    return planned!.exercises.map((e) => ({
      id: e.plan_exercise_id, name: e.name, next: e.next, rest: e.rest_seconds, last: e.last_time?.text ?? null, logged: null,
    }));
  }
  if (state !== "in_progress" || !open) return [];
  return open.exercises.map((e) => ({
    id: e.id, name: e.exercise.name, logged: e.sets.length, next: blocked ? null : e.next,
    rest: e.target?.rest_seconds ?? null, last: blocked ? null : (e.last_time?.text ?? null),
  }));
}

/** Today's workout, to read only: nothing here starts or logs anything yet. */
export default function WorkoutPage() {
  const page = useServer(workout);
  const { data } = page;
  const rows = data ? rowsOf(data) : [];
  // Today's plan is not named beside an open session: that one can be from another day.
  const card = data && {
    ...data,
    planned: data.planned && data.state !== "in_progress"
      ? { ref: "", name: data.planned.name, est_minutes: data.planned.est_minutes, exercise_count: data.planned.exercises.length } : null,
  };
  return (
    <Shell title="Workout" day={data?.local_date} here="/" page={page}>
      {card && (
        <div className={css.cards}>
          <TodayCard today={card} />
          {rows.length > 0 && <ExerciseList rows={rows} />}
        </div>
      )}
    </Shell>
  );
}
