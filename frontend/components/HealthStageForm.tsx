"use client";

import Link from "next/link";
import { useState } from "react";
import { ASK_COACH, type HealthAnswers, IN_CHAT, type Injury, type InjuryDraft, injuryKey, injuryWords, dateWords, PREGNANT, QUESTIONS, readHealth, SEVERE, STRESS } from "../lib/setup";
import card from "./card.module.css";
import css from "./HealthStageForm.module.css";
import { InjuryFields } from "./InjuryFields";
import form from "./MealForm.module.css";

const focus = (h: HTMLElement | null) => h?.focus(); // outside the component, so it runs once: when the check page opens

/** Stage 5: the server takes it once, and then closes all five steps. So the answers are read back before they are sent.
 *  Nothing typed here is kept on the device. asksPregnant: not for "Male" in step 2. */
export function HealthStageForm({ asksPregnant, error, busy, save }: { asksPregnant: boolean; error: string | null; busy: boolean; save: (answers: HealthAnswers) => void }) {
  const [parq, setParq] = useState<Record<string, boolean>>({});
  const [pregnant, setPregnant] = useState("");
  const [has, setHas] = useState<boolean | null>(null);
  const [injuries, setInjuries] = useState<Injury[]>([]);
  const [draft, setDraft] = useState<InjuryDraft | null>(null);
  const [sleep, setSleep] = useState("");
  const [stress, setStress] = useState<number | null>(null);
  const [wrong, setWrong] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const answers = readHealth({ parq, pregnant: asksPregnant ? pregnant : null, has, injuries, draft, sleep, stress });
  // An earlier step can change what is asked here, so the check page is shown only while everything is answered.
  if (checking && typeof answers !== "string") {
    return (
      <div className={css.check}>
        <h3 tabIndex={-1} ref={focus}>Check your answers</h3>
        <p>After you tap Finish, these five steps can&apos;t be changed here.</p>
        <Answers answers={answers} pregnant={asksPregnant ? pregnant : null} />
        {error && <div className={form.error} role="alert">{error === IN_CHAT ? <><p>{SEVERE}</p><Link className={card.open} href={ASK_COACH}>Open the coach</Link></> : error}</div>}
        <div className={form.does}>
          <button type="button" disabled={busy} onClick={() => save(answers)}>Finish</button>
          <button type="button" className="quiet" disabled={busy} onClick={() => setChecking(false)}>Change these answers</button>
        </div>
      </div>
    );
  }
  const yesNo = (name: string, asks: string, now: boolean | undefined, set: (yes: boolean) => void) => (
    <fieldset key={name} className={form.slots}>
      <legend>{asks}</legend>
      <div>{[["No", false], ["Yes", true]].map(([said, v]) => <label key={String(said)}><input type="radio" name={name} checked={now === v} onChange={() => { set(v as boolean); setWrong(null); }} />{said}</label>)}</div>
    </fieldset>
  );
  return (
    <form className={form.form} aria-label="Your health" noValidate onSubmit={(e) => {
      e.preventDefault();
      setWrong(typeof answers === "string" ? answers : null);
      setChecking(typeof answers !== "string");
    }}>
      <div className={css.intro}>
        <p>If you answer yes to any of the health questions, please check with a doctor before you start training. Please answer them as they are.</p>
        <p>Chest pain or feeling faint right now? Don&apos;t fill this in: call 112.</p>
      </div>
      {Object.entries(QUESTIONS).map(([k, [asks]]) => yesNo(k, asks, parq[k], (yes) => setParq({ ...parq, [k]: yes })))}
      {asksPregnant && (
        <fieldset className={form.slots}>
          <legend>Are you pregnant?</legend>
          <div>{Object.entries(PREGNANT).map(([k, said]) => <label key={k}><input type="radio" name="pregnant" checked={pregnant === k} onChange={() => { setPregnant(k); setWrong(null); setChecking(false); }} />{said}</label>)}</div>
        </fieldset>
      )}
      {yesNo("injuries", "Any injuries or pain now?", has ?? undefined, setHas)}
      {has && <InjuryFields list={injuries} set={(l) => { setInjuries(l); setWrong(null); }} draft={draft} type={(d) => { setDraft(d); setWrong(null); }} />}
      <div className={form.field}>
        <label htmlFor="sleep">How many hours do you usually sleep? (optional)</label>
        <input id="sleep" inputMode="decimal" autoComplete="off" value={sleep} onChange={(e) => { setSleep(e.target.value); setWrong(null); }} />
      </div>
      <fieldset className={`${form.slots} ${css.stress}`}>
        <legend>How stressed are you usually? 1 is very low, 5 is very high. (optional)</legend>
        <div>{STRESS.map((n) => <label key={n}><input type="radio" name="stress" checked={stress === n} onChange={() => setStress(n)} />{n}</label>)}</div>
      </fieldset>
      {wrong && <p className={form.error} role="alert">{wrong}</p>}
      <div className={form.does}><button type="submit">Check your answers</button></div>
    </form>
  );
}

function Answers({ answers: a, pregnant }: { answers: HealthAnswers; pregnant: string | null }) {
  const yes = Object.entries(QUESTIONS).filter(([k]) => a.parq[k]);
  return (
    <section className={card.card} aria-label="Your health">
      <h2>Your health</h2>
      {yes.length === 0 ? <p className={card.line}>You answered no to all seven health questions.</p> : yes.map(([k, [, short]]) => <p key={k} className={card.line}>Yes: {short}</p>)}
      {yes.length > 0 && yes.length < Object.keys(QUESTIONS).length && <p className={card.line}>No to the other health questions</p>}
      {pregnant !== null && <p className={card.line}>Pregnant: {PREGNANT[pregnant].toLowerCase()}</p>}
      {a.injuries.length === 0 && <p className={card.line}>Injuries or pain: none</p>}
      {a.injuries.map((i) => <p key={injuryKey(i)} className={card.line}>{injuryWords(i)}{i.onset_date && `, since ${dateWords(i.onset_date)}`}</p>)}
      {a.sleep_typical_hours !== undefined && <p className={card.line}>Usual sleep: {a.sleep_typical_hours} hours</p>}
      {a.stress_typical !== undefined && <p className={card.line}>Usual stress: {a.stress_typical} of 5</p>}
    </section>
  );
}
