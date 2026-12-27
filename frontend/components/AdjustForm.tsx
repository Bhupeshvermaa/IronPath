"use client";

import { useState } from "react";
import { type Chosen, type Figures, readChosen } from "../lib/plan";
import form from "./MealForm.module.css";

const focus = (input: HTMLInputElement | null) => input?.focus(); // the button that opened the form is gone

/** The user's own figures in place of the suggested ones, before the plan starts. The server takes them as typed or refuses them with the range.
 *  Without macros (a medical condition) only calories can be set. */
export function AdjustForm({ now, error, busy, save, cancel }: { now: Figures; error: string | null; busy: boolean; save: (chosen: Chosen) => void; cancel: () => void }) {
  const [typed, setTyped] = useState({ kcal: String(now.kcal), protein_g: String(now.protein_g ?? ""), fat_g: String(now.fat_g ?? "") });
  const [wrong, setWrong] = useState<string | null>(null);
  const macros = now.protein_g !== null;
  const said = wrong ?? error;
  const box = (key: keyof typeof typed, label: string) => (
    <div className={form.field}>
      <label htmlFor={`own-${key}`}>{label}</label>
      <input id={`own-${key}`} ref={key === "kcal" ? focus : undefined} inputMode="numeric" autoComplete="off" value={typed[key]} onChange={(e) => { setTyped({ ...typed, [key]: e.target.value }); setWrong(null); }} />
    </div>
  );
  return (
    <form className={form.form} aria-label="Your own daily targets" noValidate onSubmit={(e) => {
      e.preventDefault();
      const chosen = readChosen(typed, macros);
      setWrong(typeof chosen === "string" ? chosen : null);
      if (typeof chosen !== "string") save(chosen);
    }}>
      {box("kcal", "Calories a day")}
      {macros && box("protein_g", "Protein, in grams")}
      {macros && box("fat_g", "Fat, in grams")}
      {macros && <p className={form.hint}>Carbs are what&apos;s left. You see them after saving.</p>}
      {said && <p className={form.error} role="alert">{said}</p>}
      <div className={form.does}>
        <button type="submit" disabled={busy}>Save</button>
        <button type="button" className="quiet" disabled={busy} onClick={cancel}>Keep it as it was</button>
      </div>
    </form>
  );
}
