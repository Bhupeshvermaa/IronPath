"use client";

import { type FormEvent, useId, useState } from "react";
import { ACTIVITIES, type CardioSaid, detailsOf, EFFORTS, FIELDS, readCardio, startFor, type TypedCardio } from "../lib/cardio";
import type { LoggedCardio, PainRules } from "../lib/types";
import css from "./MealForm.module.css";
import { NOTE_HELP, NOTE_MAX } from "./NoteCard";
import { PainFields } from "./PainFields";

const NOT_SAVED = "This device couldn't save it, so nothing was logged. Your browser may be blocking storage, or it is full.";

/** One cardio entry. Nothing is chosen for the user but the start time: now less the minutes, shown and free to change.
 *  old: the entry being edited. save: false when this device could not store it. */
export function CardioForm({ rules, tz, start, old, name, save, cancel }: {
  rules: PainRules; tz: string; start: TypedCardio; old?: LoggedCardio; name: string; save: (said: CardioSaid) => boolean; cancel: () => void;
}) {
  const id = useId();
  const [typed, setTyped] = useState(start);
  const [own, setOwn] = useState(start.started !== ""); // the start time is the user's: the minutes no longer move it
  const [error, setError] = useState<string | null>(null);
  const put = (over: Partial<TypedCardio>) => setTyped((t) => ({ ...t, ...over }));

  function submit(e: FormEvent) {
    e.preventDefault();
    const said = readCardio(typed, new Date(), tz, old);
    if (typeof said === "string") return setError(said);
    if (!save(said)) setError(NOT_SAVED);
  }
  return (
    <form className={css.form} onSubmit={submit} noValidate aria-label={name}>
      <fieldset className={css.slots}>
        <legend>Which activity?</legend>
        <div>
          {ACTIVITIES.map(([value, said]) => (
            <label key={value}><input type="radio" name={`${id}-activity`} checked={typed.activity === value} onChange={() => put({ activity: value })} />{said}</label>
          ))}
        </div>
      </fieldset>
      <div className={css.field}>
        <label htmlFor={`${id}-minutes`}>Minutes</label>
        <input id={`${id}-minutes`} inputMode="numeric" autoComplete="off" value={typed.minutes}
          onChange={(e) => put({ minutes: e.target.value, ...(!own && { started: startFor(e.target.value, new Date(), tz) }) })} />
      </div>
      <div className={css.field}>
        <label htmlFor={`${id}-started`}>Started</label>
        <input id={`${id}-started`} type="datetime-local" value={typed.started} onChange={(e) => {
          setOwn(true);
          put({ started: e.target.value });
        }} />
      </div>
      <fieldset className={css.slots}>
        <legend>How hard? (optional)</legend>
        <div>
          {EFFORTS.map(([value, said]) => (
            <label key={value}><input type="radio" name={`${id}-effort`} checked={typed.effort === value} onChange={() => put({ effort: value })}
              onClick={() => typed.effort === value && put({ effort: "" })} />{said}</label>
          ))}
        </div>
      </fieldset>
      {detailsOf(typed.activity).map((d) => (
        <div key={d} className={css.field}>
          <label htmlFor={`${id}-${d}`}>{FIELDS[d].label}, optional</label>
          <input id={`${id}-${d}`} inputMode="decimal" autoComplete="off" value={typed[d]} onChange={(e) => put({ [d]: e.target.value })} />
        </div>
      ))}
      <PainFields id={id} pain={typed.pain} rules={rules} had={start.pain !== null} from="this entry" put={(pain) => put({ pain })} />
      <div className={css.field}>
        <label htmlFor={`${id}-note`}>Note (optional)</label>
        <textarea id={`${id}-note`} rows={2} maxLength={NOTE_MAX} value={typed.note} onChange={(e) => put({ note: e.target.value })} />
        <p className={css.hint}>{NOTE_HELP}</p>
      </div>
      {error && <p className={css.error} role="alert">{error}</p>}
      <div className={css.does}>
        <button type="submit">{name}</button>
        <button type="button" className="quiet" onClick={cancel}>Close</button>
      </div>
    </form>
  );
}
