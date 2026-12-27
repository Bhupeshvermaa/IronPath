"use client";

import { useState } from "react";
import { type Goal, GOALS, MOST_OTHERS, SUCCESS, toggled } from "../lib/setup";
import css from "./MealForm.module.css";

/** Stage 1. Nothing is preselected on a first visit. The server decides whether the date is after today, in the profile's timezone. */
export function GoalForm({ goal, error, busy, save, cancel }: {
  goal: Goal | null; error: string | null; busy: boolean; save: (goal: Goal) => void; cancel?: () => void;
}) {
  const [main, setMain] = useState(goal?.primary_goal ?? "");
  const [others, setOthers] = useState(goal?.secondary_goals ?? []);
  const [success, setSuccess] = useState(goal?.success ?? []);
  const [date, setDate] = useState(goal?.target_date ?? "");
  const full = others.length >= MOST_OTHERS;
  return (
    <form className={css.form} aria-label="Your goal" onSubmit={(e) => {
      e.preventDefault();
      if (main) save({ primary_goal: main, secondary_goals: others, success, target_date: date || null });
    }}>
      <fieldset className={css.slots}>
        <legend>What is your main goal?</legend>
        <div>
          {Object.entries(GOALS).map(([k, said]) => (
            <label key={k}><input type="radio" name="main" required checked={main === k} onChange={() => { setMain(k); setOthers(others.filter((x) => x !== k)); }} />{said}</label>
          ))}
        </div>
      </fieldset>
      {main && (
        <fieldset className={css.slots}>
          <legend>Any other goals? Up to {MOST_OTHERS} (optional)</legend>
          <div>
            {Object.entries(GOALS).filter(([k]) => k !== main).map(([k, said]) => (
              <label key={k}><input type="checkbox" checked={others.includes(k)} disabled={full && !others.includes(k)} onChange={() => setOthers(toggled(others, k))} />{said}</label>
            ))}
          </div>
        </fieldset>
      )}
      <fieldset className={css.slots}>
        <legend>What would success look like? (optional)</legend>
        <div>
          {Object.entries(SUCCESS).map(([k, said]) => (
            <label key={k}><input type="checkbox" checked={success.includes(k)} onChange={() => setSuccess(toggled(success, k))} />{said}</label>
          ))}
        </div>
      </fieldset>
      <div className={css.field}>
        <label htmlFor="target">A date you&apos;re working towards (optional)</label>
        <input id="target" type="date" value={date} onChange={(e) => setDate(e.target.value)} />
      </div>
      {error && <p className={css.error} role="alert">{error}</p>}
      <div className={css.does}>
        <button type="submit" disabled={busy}>Save</button>
        {cancel && <button type="button" className="quiet" disabled={busy} onClick={cancel}>Keep it as it was</button>}
      </div>
    </form>
  );
}
