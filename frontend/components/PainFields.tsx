import type { ReactNode } from "react";
import type { TypedPain } from "../lib/sets";
import type { PainRules } from "../lib/types";
import css from "./Training.module.css";

const SCORES = Array.from({ length: 10 }, (_, i) => String(i + 1)); // no 0: it would quietly end an older pain in the same place
const SIDES = [["left", "Left"], ["right", "Right"], ["unsure", "Both, or not sure"]];
const FEELS = [["sharp", "Sharp"], ["joint", "In the joint"], ["dull", "Dull"], ["unsure", "Not sure"]];
const words = (region: string) => region.charAt(0).toUpperCase() + region.slice(1).replaceAll("_", " ");

/** What hurt in this set or cardio. Nothing is chosen for the user; the regions are the server's. had: it was saved with a pain. beside: the button next to the closed one. */
export function PainFields({ id, pain, rules, had, from = "this set", beside, put }: { id: string; pain: TypedPain | null; rules: PainRules; had: boolean; from?: string; beside?: ReactNode; put: (p: TypedPain | null) => void }) {
  if (!pain) {
    return (
      <div className={css.field}>
        <div className={css.pair}><button type="button" className="quiet pain" onClick={() => put({ score: "", region: "", side: "", quality: "" })}>Something hurt?</button>{beside}</div>
        {had && <p className={css.muted}>The pain will be removed from {from}. If it paused your training, the pause stays until a doctor has checked you.</p>}
      </div>
    );
  }
  const pick = (name: "score" | "side" | "quality", legend: string, choices: string[][], look = "") => (
    <fieldset className={`${css.choices} ${look}`}>
      <legend>{legend}</legend>
      <div>
        {choices.map(([value, said]) => (
          <label key={value}><input type="radio" name={`${id}-${name}`} checked={pain[name] === value} onChange={() => put({ ...pain, [name]: value })} />{said}</label>
        ))}
      </div>
    </fieldset>
  );
  return (
    <>
      {pick("score", "How bad is the pain? 1 is very mild, 10 is the worst.", SCORES.map((n) => [n, n]), css.ten)}
      <div className={css.field}>
        <label htmlFor={`${id}-region`}>Where does it hurt?</label>
        <select id={`${id}-region`} value={pain.region} onChange={(e) => put({ ...pain, region: e.target.value, side: "" })}>
          <option value="">Choose</option>
          {rules.regions.map((r) => <option key={r} value={r}>{words(r)}</option>)}
        </select>
      </div>
      {rules.sided.includes(pain.region) && pick("side", "Which side?", SIDES, css.three)}
      {pick("quality", "How does it feel? (optional)", FEELS)}
      <div><button type="button" className="quiet" onClick={() => put(null)}>Nothing hurt</button></div>
    </>
  );
}
