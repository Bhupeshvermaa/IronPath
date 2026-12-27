"use client";

import { type FormEvent, useId, useState } from "react";
import { ACTIVITIES, type CardioSaid, detailsOf, EFFORTS, FIELDS, readCardio, startFor, type TypedCardio } from "../lib/cardio";
import type { LoggedCardio, PainRules } from "../lib/types";
import { ActivityIcon } from "./ActivityIcon";
import { NOTE_HELP, NOTE_MAX } from "./NoteCard";
import { PainFields } from "./PainFields";
import css from "./Training.module.css";
import { Wrong } from "./Wrong";

const NOT_SAVED = "This device couldn't save it, so nothing was logged. Your browser may be blocking storage, or it is full.";

const SAVE: Record<string, string> = {
  walk: "Save walk", incline_walk: "Save incline walk", run: "Save run", cycle: "Save bike ride", swim: "Save swim", cross_trainer: "Save cross trainer session", stair: "Save stair session", other: "Save activity",
};
const QUICK = ["20", "30", "45"];
const MOST = 600; // the server's own, as in lib/cardio.ts
/** What a tap on − or + gives: 5 minutes less or more, from 1 to 600. Null when there is nothing to change, or what is typed is no number. */
function stepped(minutes: string, by: 1 | -1): string | null {
  const t = minutes.trim().replace(",", ".");
  if (t !== "" && !/^\d+(\.\d+)?$/.test(t)) return null;
  const n = Math.floor(Number(t));
  if (by < 0 ? n <= 1 : n >= MOST) return null;
  return String(Math.min(MOST, Math.max(1, n + by * 5)));
}

/** One cardio entry. Nothing is chosen for the user but the start time: now less the minutes, shown and free to change.
 *  old: the entry being edited. save: false when this device could not store it. */
export function CardioForm({ rules, tz, start, old, name, save, cancel }: {
  rules: PainRules; tz: string; start: TypedCardio; old?: LoggedCardio; name: string; save: (said: CardioSaid) => boolean; cancel: () => void;
}) {
  const id = useId();
  const [typed, setTyped] = useState(start);
  const [own, setOwn] = useState(start.started !== ""); // the start time is the user's: the minutes no longer move it
  const [error, setError] = useState<string | null>(null);

  const details = detailsOf(typed.activity);
  const [more, setMore] = useState(details.some((d) => start[d] !== ""));
  const [noting, setNoting] = useState(start.note !== "");
  const put = (over: Partial<TypedCardio>) => setTyped((t) => ({ ...t, ...over }));
  const setMinutes = (minutes: string) => put({ minutes, ...(!own && { started: startFor(minutes, new Date(), tz) }) });

  function submit(e: FormEvent) {
    e.preventDefault();
    const said = readCardio(typed, new Date(), tz, old);
    if (typeof said === "string") {
      if (details.some((d) => typed[d].trim())) setMore(true); // the mistake may be in there
      return setError(said);
    }
    if (!save(said)) setError(NOT_SAVED);
  }
  const step = (by: 1 | -1) => {
    const to = stepped(typed.minutes, by);
    return <button type="button" aria-label={by < 0 ? "Less time" : "More time"} disabled={to === null} onClick={() => to !== null && setMinutes(to)}>{by < 0 ? "−" : "+"}</button>;
  };
  const names = details.map((d) => FIELDS[d].label.split(" ")[0]);
  const said = names.map((n, i) => (i ? n.toLowerCase() : n)).join(", ").replace(/, ([^,]*)$/, " or $1");
  const note = !noting && <button type="button" className="quiet" aria-label="Add a note to this cardio" onClick={() => setNoting(true)}>Add a note</button>;
  return (
    <form className={css.form} onSubmit={submit} noValidate aria-label={name}>
      <div className={css.top}><p>{old ? "Change cardio" : "Log cardio"}</p><button type="button" className="quiet" onClick={cancel}>Close</button></div>
      <fieldset className={`${css.choices} ${css.tiles}`}>
        <legend>Which activity?</legend>
        <div>
          {ACTIVITIES.map(([value, words]) => (
            <label key={value}><input type="radio" name={`${id}-activity`} checked={typed.activity === value} onChange={() => put({ activity: value })} /><ActivityIcon activity={value} />{words}</label>
          ))}
        </div>
      </fieldset>
      <div className={css.minutes}>
        <div className={css.stepper}>
          {step(-1)}
          <div>
            <input id={`${id}-minutes`} inputMode="numeric" autoComplete="off" value={typed.minutes} onChange={(e) => setMinutes(e.target.value)} />
            <label htmlFor={`${id}-minutes`}>Minutes</label>
          </div>
          {step(1)}
        </div>
        <div className={css.quick}>
          {QUICK.map((n) => <button key={n} type="button" aria-pressed={typed.minutes === n} onClick={() => setMinutes(n)}>{n} min</button>)}
        </div>
      </div>
      <div className={css.field}>
        <label htmlFor={`${id}-started`}>Started</label>
        <input id={`${id}-started`} type="datetime-local" value={typed.started} onChange={(e) => {
          setOwn(true);
          put({ started: e.target.value });
        }} />
      </div>
      <fieldset className={`${css.choices} ${css.three} ${css.hard}`}>
        <legend>How hard <span>(optional)</span></legend>
        <div>
          {EFFORTS.map(([value, words]) => (
            <label key={value}><input type="radio" name={`${id}-effort`} checked={typed.effort === value} onChange={() => put({ effort: value })}
              onClick={() => typed.effort === value && put({ effort: "" })} />{words}</label>
          ))}
        </div>
      </fieldset>
      {typed.activity && !details.length && <p className={css.muted}>No extra details for this activity.</p>}
      {details.length > 0 && (
        <div className={css.details}>
          <button type="button" aria-expanded={more} onClick={() => setMore(!more)}>
            <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d={more ? "M3 6l5 5 5-5" : "M6 3l5 5-5 5"} /></svg>
            {said} (optional)
          </button>
          {more && (
            <div>
              {details.map((d) => (
                <div key={d} className={css.field}>
                  <label htmlFor={`${id}-${d}`}>{FIELDS[d].label}</label>
                  <input id={`${id}-${d}`} inputMode="decimal" autoComplete="off" value={typed[d]} onChange={(e) => put({ [d]: e.target.value })} />
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      <PainFields id={id} pain={typed.pain} rules={rules} had={start.pain !== null} from="this entry" beside={note} put={(pain) => put({ pain })} />
      {typed.pain && note && <div className={css.pair}>{note}</div>}
      {noting && (
        <div className={css.field}>
          <label htmlFor={`${id}-note`}>Note (optional)</label>
          <textarea id={`${id}-note`} rows={2} maxLength={NOTE_MAX} value={typed.note} onChange={(e) => put({ note: e.target.value })} />
          <p className={css.muted}>{NOTE_HELP}</p>
        </div>
      )}
      <div className={css.save}>
        {error && <Wrong alert>{error}</Wrong>}
        <button type="submit">{old ? name : (SAVE[typed.activity] ?? name)}</button>
      </div>
    </form>
  );
}
