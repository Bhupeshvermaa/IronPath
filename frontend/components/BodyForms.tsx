"use client";

import { type FormEvent, type ReactNode, useState } from "react";
import { amount, feelingRequest, hours, KINDS, readNumber, sleepRequest, weightName, weightRequest } from "../lib/body";
import { clock, localAt } from "../lib/day";
import type { Answers, BodyDay, Existing, Night, Weight } from "../lib/types";
import { type Sending, useSend } from "../lib/useSend";
import css from "./MealForm.module.css";

const UNSURE = "We got no answer, so this may or may not be saved. Try again: it can't be saved twice.";

/** What a form needs from the page. leave: closes the form and loads the day again. */
export type Page = {
  day: BodyDay; ended: (e: unknown, token: string) => boolean; saved: () => void; moved: () => void; leave: () => void;
};

/** The buttons under a form, and the question when one is already logged. */
function Send({ sending, words, name, cancel, leave }: {
  sending: Sending; words?: (e: Existing) => string; name: string; cancel?: () => void; leave: () => void;
}) {
  const { busy, error, unsure, taken } = sending;
  if (taken && words && !unsure) {
    return (
      <div key="taken" className={css.form} role="group" aria-label="Already logged">
        <p role="alert">{words(taken.existing)} Replace it?</p>
        {/* "Keep it" comes first, where Save was, and both are new buttons: a double tap replaces nothing */}
        <div className={css.does}>
          <button key="keep" type="button" className="quiet" onClick={leave} disabled={busy}>Keep it</button>
          <button key="replace" type="button" onClick={sending.replace} disabled={busy}>{busy ? "Saving…" : "Replace it"}</button>
        </div>
      </div>
    );
  }
  return (
    <div key="save" className={css.form}>
      {(unsure || error) && <p className={css.error} role="alert">{unsure ? UNSURE : error}</p>}
      <div className={css.does}>
        <button type="submit" disabled={busy}>{busy ? "Saving…" : unsure ? "Try again" : name}</button>
        {unsure ? <button type="button" className="quiet" onClick={leave} disabled={busy}>Check what&apos;s saved</button>
          : cancel && <button type="button" className="quiet" onClick={cancel} disabled={busy}>Cancel</button>}
      </div>
    </div>
  );
}

function Form({ label, sending, submit, children, ...rest }: {
  label: string; sending: Sending; submit: () => void; children: ReactNode; words?: (e: Existing) => string; name: string; cancel?: () => void; leave: () => void;
}) {
  function go(e: FormEvent) {
    e.preventDefault();
    if (sending.unsure) return void sending.send(sending.unsure);
    if (!sending.taken) submit();
  }
  return (
    <form className={css.form} onSubmit={go} noValidate aria-label={label}>
      <fieldset className={css.form} disabled={sending.locked}>{children}</fieldset>
      <Send sending={sending} {...rest} />
    </form>
  );
}

function NumberField({ id, label, hint, value, set }: { id: string; label: string; hint?: string; value: string; set: (v: string) => void }) {
  return (
    <div className={css.field}>
      <label htmlFor={id}>{label}</label>
      <input id={id} inputMode="decimal" autoComplete="off" value={value} onChange={(e) => set(e.target.value)} aria-describedby={hint && `${id}-hint`} />
      {hint && <p id={`${id}-hint`} className={css.hint}>{hint}</p>}
    </div>
  );
}

/** old: the night being edited. */
export function SleepForm({ page, old = null, cancel }: { page: Page; old?: Night | null; cancel?: () => void }) {
  const { day } = page;
  const [typed, setTyped] = useState(old ? String(old.hours) : "");
  const sending = useSend(page);

  function submit() {
    const n = readNumber(typed, day.limits.sleep_hours, "hours", 1);
    if (typeof n === "string") return sending.setError(n);
    void sending.send(sleepRequest(n, day.date, old));
  }
  return (
    <Form label={old ? "Edit sleep" : "Log sleep"} sending={sending} submit={submit} name={old ? "Save change" : "Save sleep"} cancel={cancel} leave={page.leave}
      words={(e) => `You already logged your sleep for this day${e.hours === undefined ? "" : `: ${hours(e.hours)}`}.`}>
      <NumberField id="hours" label="Hours slept" hint="The night you woke up from on this day. Seven and a half hours is 7.5." value={typed} set={setTyped} />
    </Form>
  );
}

/** old: the weight being edited. Its kg is missing in supportive mode: then the box starts empty. */
export function WeightForm({ page, old = null, cancel }: { page: Page; old?: Weight | null; cancel?: () => void }) {
  const { day } = page;
  const tz = day.timezone;
  const [typed, setTyped] = useState(old?.kg === undefined ? "" : String(old.kg));
  const [series, setSeries] = useState(old?.series ?? "");
  const [time, setTime] = useState(() => {
    if (old) return localAt(new Date(old.measured_at), tz).time;
    const now = localAt(new Date(), tz);
    return now.day === day.date ? now.time : "";
  });
  const sending = useSend(page);

  function submit() {
    const kg = readNumber(typed, day.limits.kg, "kg", 2);
    if (typeof kg === "string") return sending.setError(kg);
    if (!KINDS.some(([k]) => k === series)) return sending.setError("Choose when you weighed yourself.");
    if (!time) return sending.setError("Add the time you weighed yourself.");
    void sending.send(weightRequest(kg, series, day.date, time, tz, old));
  }
  return (
    <Form label={old ? "Edit weight" : "Log weight"} sending={sending} submit={submit} name={old ? "Save change" : "Save weight"} cancel={cancel} leave={page.leave}
      words={(e) => {
        const what = series === "unspecified" ? "a weight of this kind" : `${series === "evening" ? "an" : "a"} ${weightName(series).toLowerCase()}`;
        return `You already logged ${what} for this day${e.kg === undefined ? "" : `: ${amount(e.kg)} kg`}${e.measured_at ? ` at ${clock(e.measured_at, tz)}` : ""}.`;
      }}>
      <NumberField id="kg" label="Weight in kg" value={typed} set={setTyped} />
      <fieldset className={css.slots}>
        <legend>When did you weigh yourself?</legend>
        <div>
          {KINDS.map(([k, name]) => (
            <label key={k}><input type="radio" name="series" checked={series === k} onChange={() => setSeries(k)} />{name}</label>
          ))}
        </div>
      </fieldset>
      <div className={css.field}>
        <label htmlFor="time">Time</label>
        <input id="time" type="time" value={time} onChange={(e) => setTime(e.target.value)} />
      </div>
    </Form>
  );
}

const SCALE: [number, string][] = [1, 2, 3, 4, 5].map((n) => [n, String(n)]);
const QUESTIONS: { name: keyof Answers; asks: string; choices: [number | boolean, string][] }[] = [
  { name: "energy", asks: "Energy", choices: SCALE },
  { name: "stress", asks: "Stress", choices: SCALE },
  { name: "sleep_fragmented", asks: "Was your sleep broken?", choices: [[true, "Yes"], [false, "No"]] },
];

/** remove: takes the answer away for this day; null when it is gone, else what to say. */
export function FeelingForm({ page, remove }: { page: Page; remove: (id: string, name: keyof Answers) => Promise<string | null> }) {
  const { day } = page;
  const [picked, setPicked] = useState<Partial<Answers>>({}); // only what was tapped here; the rest shows what is already told
  const [removing, setRemoving] = useState(false);
  const sending = useSend(page);

  function submit() {
    const request = feelingRequest(picked, day.feeling, day.date);
    if (!request) return sending.setError("Choose an answer first.");
    void sending.send(request);
  }
  async function takeOut(id: string, name: keyof Answers) {
    setRemoving(true);
    sending.setError(null);
    sending.setError(await remove(id, name));
    setPicked(({ [name]: _, ...rest }) => rest);
    setRemoving(false);
  }
  return (
    <Form label="How you feel" sending={removing ? { ...sending, busy: true, locked: true } : sending} submit={submit} name="Save answers" leave={page.leave}>
      <p className={css.hint}>For energy and stress, 1 is very low and 5 is very high. Answer any you like.</p>
      {QUESTIONS.map(({ name, asks, choices }) => {
        const told = day.feeling[name];
        const now = picked[name] ?? told?.value;
        return (
          <div key={name} className={css.field}>
            <fieldset className={choices === SCALE ? `${css.slots} ${css.scale}` : css.slots}>
              <legend>{asks}</legend>
              <div>
                {choices.map(([value, said]) => (
                  <label key={said}><input type="radio" name={name} checked={now === value} onChange={() => setPicked((p) => ({ ...p, [name]: value }))} />{said}</label>
                ))}
              </div>
            </fieldset>
            {told && <button type="button" className={`quiet ${css.takeOut}`} onClick={() => void takeOut(told.id, name)} aria-label={`Remove your answer: ${asks}`}>Remove</button>}
          </div>
        );
      })}
    </Form>
  );
}
