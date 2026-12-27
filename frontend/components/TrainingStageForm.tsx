"use client";

import { useState } from "react";
import { DAYS, EXPERIENCE, KIT, kitName, PLACES, readKit, readTraining, toggled, type Training, type TrainingAnswers } from "../lib/setup";
import form from "./MealForm.module.css";
import css from "./TrainingStageForm.module.css";

const list = new Intl.ListFormat("en-IN", { type: "conjunction" });

/** Stage 3. Nothing is preselected on a first visit, and nothing is judged: the plan says itself when it gives fewer days.
 *  training: what is saved, which may miss a part. done: this step was answered before, so an empty list at home means "nothing". */
export function TrainingStageForm({ training, done, error, busy, save, cancel }: {
  training: Training | null; done: boolean; error: string | null; busy: boolean; save: (answers: TrainingAnswers) => void; cancel?: () => void;
}) {
  const saved = readKit(training?.equipment ?? []);
  const [experience, setExperience] = useState(training?.experience ?? "");
  const [days, setDays] = useState(training?.training_days ?? null);
  const [minutes, setMinutes] = useState(training?.session_minutes == null ? "" : String(training.session_minutes));
  const [place, setPlace] = useState(training?.training_location ?? "");
  const [kit, setKit] = useState(saved.known);
  const [none, setNone] = useState(done && training?.training_location !== "gym" && !training?.equipment.length);
  const [wrong, setWrong] = useState<string | null>(null);
  const said = wrong ?? error;
  const choices = [...Object.keys(KIT), ...saved.known.filter((k) => !Object.hasOwn(KIT, k))];
  return (
    <form className={form.form} aria-label="Your training" noValidate onSubmit={(e) => {
      e.preventDefault();
      const answers = readTraining({ experience, days, minutes, place, kit, none });
      setWrong(typeof answers === "string" ? answers : null);
      if (typeof answers !== "string") save(answers);
    }}>
      <fieldset className={`${form.slots} ${css.wide}`}>
        <legend>How much strength training have you done?</legend>
        <div>
          {Object.entries(EXPERIENCE).map(([k, [name, means]]) => (
            <label key={k}><input type="radio" name="experience" checked={experience === k} onChange={() => setExperience(k)} /><span><strong>{name}</strong> <span className={css.means}>{means}</span></span></label>
          ))}
        </div>
      </fieldset>
      <fieldset className={`${form.slots} ${css.days}`}>
        <legend>How many days a week can you train?</legend>
        <div>
          {DAYS.map((n) => <label key={n}><input type="radio" name="days" checked={days === n} onChange={() => setDays(n)} />{n}</label>)}
        </div>
      </fieldset>
      <div className={form.field}>
        <label htmlFor="minutes">How many minutes for each session?</label>
        <input id="minutes" inputMode="numeric" autoComplete="off" value={minutes} onChange={(e) => setMinutes(e.target.value)} aria-describedby="minutes-hint" />
        <p id="minutes-hint" className={form.hint}>Include the warm-up.</p>
      </div>
      <fieldset className={form.slots}>
        <legend>Where will you train?</legend>
        <div>
          {Object.entries(PLACES).map(([k, words]) => <label key={k}><input type="radio" name="place" checked={place === k} onChange={() => setPlace(k)} />{words}</label>)}
        </div>
      </fieldset>
      {place === "gym" && Boolean(training?.equipment.length) && <p className={form.hint}>Saving this takes your home equipment off your answers.</p>}
      {(place === "home" || place === "both") && (
        <fieldset className={form.slots}>
          <legend>What do you have at home?</legend>
          <div>
            {choices.map((k) => <label key={k}><input type="checkbox" checked={kit.includes(k)} onChange={() => { setKit(toggled(kit, k)); setNone(false); }} />{kitName(k)}</label>)}
            <label><input type="checkbox" checked={none} onChange={() => { setNone(!none); setKit([]); }} />None of these</label>
          </div>
          {saved.other.length > 0 && <p className={form.hint}>You also told us about: {list.format(saved.other)}. No exercise here uses {saved.other.length === 1 ? "it" : "them"}, so saving takes {saved.other.length === 1 ? "it" : "them"} off your answers.</p>}
        </fieldset>
      )}
      {said && <p className={form.error} role="alert">{said}</p>}
      <div className={form.does}>
        <button type="submit" disabled={busy}>Save</button>
        {cancel && <button type="button" className="quiet" disabled={busy} onClick={cancel}>Keep it as it was</button>}
      </div>
    </form>
  );
}
