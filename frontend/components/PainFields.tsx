import type { TypedPain } from "../lib/sets";
import type { PainRules } from "../lib/types";
import css from "./MealForm.module.css";

const SCORES = Array.from({ length: 10 }, (_, i) => String(i + 1)); // no 0: it would quietly end an older pain in the same place
const SIDES = [["left", "Left"], ["right", "Right"], ["unsure", "Both, or not sure"]];
const FEELS = [["sharp", "Sharp"], ["joint", "In the joint"], ["dull", "Dull"], ["unsure", "Not sure"]];
const words = (region: string) => region.charAt(0).toUpperCase() + region.slice(1).replaceAll("_", " ");

/** What hurt in this set or cardio. Nothing is chosen for the user; the regions are the server's. had: it was saved with a pain. */
export function PainFields({ id, pain, rules, had, from = "this set", put }: { id: string; pain: TypedPain | null; rules: PainRules; had: boolean; from?: string; put: (p: TypedPain | null) => void }) {
  if (!pain) {
    return (
      <div className={css.field}>
        <div><button type="button" className="quiet pain" onClick={() => put({ score: "", region: "", side: "", quality: "" })}>Something hurt?</button></div>
        {had && <p className={css.hint}>The pain will be removed from {from}. If it paused your training, the pause stays until a doctor has checked you.</p>}
      </div>
    );
  }
  const pick = (name: "score" | "side" | "quality", legend: string, choices: string[][], scale = false) => (
    <fieldset className={scale ? `${css.slots} ${css.scale}` : css.slots}>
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
      {pick("score", "How bad is the pain? 1 is very mild, 10 is the worst.", SCORES.map((n) => [n, n]), true)}
      <div className={css.field}>
        <label htmlFor={`${id}-region`}>Where does it hurt?</label>
        <select id={`${id}-region`} className={css.pick} value={pain.region} onChange={(e) => put({ ...pain, region: e.target.value, side: "" })}>
          <option value="">Choose</option>
          {rules.regions.map((r) => <option key={r} value={r}>{words(r)}</option>)}
        </select>
      </div>
      {rules.sided.includes(pain.region) && pick("side", "Which side?", SIDES)}
      {pick("quality", "How does it feel? (optional)", FEELS)}
      <div><button type="button" className="quiet" onClick={() => put(null)}>Nothing hurt</button></div>
    </>
  );
}
