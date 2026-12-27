"use client";

import { useState } from "react";
import { type Body, type BodyAnswers, type HeightUnit, openHeight, readBody, SEX, switchHeight, WEIGHED } from "../lib/setup";
import own from "./BodyStageForm.module.css";
import css from "./MealForm.module.css";

/** Stage 2. Nothing is preselected on a first visit, and nothing is worked out from the numbers. body: what was saved, which may miss a part. */
export function BodyStageForm({ body, error, busy, save, cancel }: {
  body: Body | null; error: string | null; busy: boolean; save: (answers: BodyAnswers) => void; cancel?: () => void;
}) {
  const start = (n: number | null | undefined) => (n == null ? "" : String(n));
  const [typed, setTyped] = useState({ weight: start(body?.weight_kg), waist: start(body?.waist_cm) });
  const [height, setHeight] = useState(openHeight(body?.height_cm ?? null));
  const [weighed, setWeighed] = useState(body?.weighed ?? "");
  const [sex, setSex] = useState(body?.sex_for_energy ?? "");
  const [wrong, setWrong] = useState<string | null>(null);
  const said = wrong ?? error;
  const number = (name: keyof typeof typed, label: string, hint?: string) => (
    <div className={css.field}>
      <label htmlFor={name}>{label}</label>
      <input id={name} inputMode="decimal" autoComplete="off" value={typed[name]} onChange={(e) => setTyped({ ...typed, [name]: e.target.value })} aria-describedby={hint && `${name}-hint`} />
      {hint && <p id={`${name}-hint`} className={css.hint}>{hint}</p>}
    </div>
  );
  const tall = (name: "height" | "feet" | "inches", label: string) => (
    <div className={css.field}>
      <label htmlFor={name}>{label}</label>
      <input id={name} inputMode={name === "height" ? "decimal" : "numeric"} autoComplete="off" value={height[name]} onChange={(e) => setHeight({ ...height, [name]: e.target.value })} />
    </div>
  );
  const pick = (name: string, asks: string, choices: Record<string, string>, now: string, set: (k: string) => void, hint?: string) => (
    <fieldset className={css.slots} aria-describedby={hint && `${name}-hint`}>
      <legend>{asks}</legend>
      <div>
        {Object.entries(choices).map(([k, words]) => (
          <label key={k}><input type="radio" name={name} required checked={now === k} onChange={() => set(k)} />{words}</label>
        ))}
      </div>
      {hint && <p id={`${name}-hint`} className={css.hint}>{hint}</p>}
    </fieldset>
  );
  return (
    <form className={css.form} aria-label="Your body" onSubmit={(e) => {
      e.preventDefault();
      const answers = readBody({ ...typed, height, weighed, sex });
      setWrong(typeof answers === "string" ? answers : null);
      if (typeof answers !== "string") save(answers);
    }}>
      {pick("unit", "How do you measure your height?", { cm: "cm", ft: "ft and in" }, height.unit, (unit) => setHeight(switchHeight(height, unit as HeightUnit)))}
      {height.unit === "cm" ? tall("height", "Height in cm") : (
        <div role="group" aria-label="Height in feet and inches" className={own.two}>{tall("feet", "Feet")}{tall("inches", "Inches")}</div>
      )}
      {number("weight", "Weight in kg", body?.weight_hidden
        ? "Your saved weight isn't shown here. Type your weight again to save a change."
        : "Use a weight from today if you can. It's saved under today's date.")}
      {pick("weighed", "When did you weigh yourself?", WEIGHED, weighed, setWeighed)}
      {pick("sex", "Which formula should we use to estimate your energy needs?", SEX, sex, setSex, "If you prefer not to say, the estimate has a wider range.")}
      {number("waist", "Waist in cm (optional)")}
      {said && <p className={css.error} role="alert">{said}</p>}
      <div className={css.does}>
        <button type="submit" disabled={busy}>Save</button>
        {cancel && <button type="button" className="quiet" disabled={busy} onClick={cancel}>Keep it as it was</button>}
      </div>
    </form>
  );
}
