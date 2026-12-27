"use client";

import { useState } from "react";
import { ACTIVE, type Assessment, type PlanAnswers, readAnswers } from "../lib/plan";
import form from "./MealForm.module.css";
import wide from "./TrainingStageForm.module.css";
import { UpdateNeeded } from "./UpdateNeeded";

/** The two answers the estimate still needs. again: there was one before. own: the user set their own targets, which a changed answer replaces. */
export function ActivityForm({ inputs, again, own, error, busy, save, cancel }: {
  inputs: Assessment["inputs"]; again: boolean; own: boolean; error: string | null; busy: boolean; save: (answers: PlanAnswers) => void; cancel?: () => void;
}) {
  const [active, setActive] = useState(inputs.occupation_activity?.value ?? "");
  const [steps, setSteps] = useState(inputs.avg_steps ? inputs.avg_steps.value.toLocaleString("en-IN") : "");
  const [wrong, setWrong] = useState<string | null>(null);
  const said = wrong ?? error;
  if (active && !Object.hasOwn(ACTIVE, active)) return <UpdateNeeded title="How active your day is" />;
  return (
    <form className={form.form} aria-label="How active your day is" noValidate onSubmit={(e) => {
      e.preventDefault();
      const answers = readAnswers(active, steps);
      setWrong(typeof answers === "string" ? answers : null);
      if (typeof answers !== "string") save(answers);
    }}>
      <fieldset className={`${form.slots} ${wide.wide}`}>
        <legend>How active is your day, apart from training?</legend>
        <div>
          {Object.entries(ACTIVE).map(([k, [name, means]]) => (
            <label key={k}><input type="radio" name="active" checked={active === k} onChange={() => { setActive(k); setWrong(null); }} /><span><strong>{name}</strong> <span className={wide.means}>{means}</span></span></label>
          ))}
        </div>
      </fieldset>
      <div className={form.field}>
        <label htmlFor="steps">How many steps do you usually walk a day? (optional)</label>
        <input id="steps" inputMode="numeric" autoComplete="off" value={steps} onChange={(e) => { setSteps(e.target.value); setWrong(null); }} aria-describedby="steps-hint" />
        <p id="steps-hint" className={form.hint}>Your phone may count them. Leave it empty if you don&apos;t know.</p>
      </div>
      {own && <p className={form.hint}>If your answers change, you get new suggested targets and your own figures go.</p>}
      {said && <p className={form.error} role="alert">{said}</p>}
      <div className={form.does}>
        <button type="submit" disabled={busy}>{again ? "Work it out again" : "Work it out"}</button>
        {cancel && <button type="button" className="quiet" disabled={busy} onClick={cancel}>Keep it as it was</button>}
      </div>
    </form>
  );
}
