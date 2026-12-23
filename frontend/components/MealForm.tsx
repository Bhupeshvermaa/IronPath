"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useRef, useState } from "react";
import { ApiError, saveMeal } from "../lib/api";
import {
  amountProblem, type Draft, type DraftItem, draftProblem, mealRequest, SLOTS, withQuantity, withUnit,
} from "../lib/meal";
import { foodHref, localAt } from "../lib/day";
import { readSession } from "../lib/session";
import type { Limits, MealRequest, NoteEffect } from "../lib/types";
import { FoodSearch } from "./FoodSearch";
import css from "./MealForm.module.css";

const NOTE_MAX = 1000;
const UNSURE = "We got no answer, so this meal may or may not be saved. Try again: it can't be saved twice.";
const REFUSED: Record<string, string> = {
  bad_time: "That time hasn't come yet, or is too long ago. Please check it.",
  replaces_gone: "This meal was already changed or deleted, maybe in another tab. Go back to see it as it is now.",
  replaces_unknown: "We couldn't find the meal you're editing. Go back to see that day's meals.",
  id_conflict: "This meal couldn't be saved. Go back and check whether it's already there.",
  food_unknown: "One of these foods is no longer in our list. Remove it and add it again.",
  no_portion: "One of these foods needs its weight in grams.",
  saved_meal_unknown: "The saved meal this came from can't be found. Please log the meal as a new one.",
  notes_unavailable: "Notes can't be saved right now. Remove the note, or try again later.",
};

export function MealForm({ start, units, limits, chatText, ended }: {
  start: Draft; units: string[]; limits: Limits; chatText: string | null; ended: (e: unknown, token: string) => boolean;
}) {
  const router = useRouter();
  const [draft, setDraft] = useState(start);
  const [error, setError] = useState<string | null>(null);
  const [checked, setChecked] = useState(false); // amounts are only marked wrong after the first try to save
  const [busy, setBusy] = useState(false);
  const [unsure, setUnsure] = useState<MealRequest | null>(null); // sent with no answer: only this same request may go again
  const [said, setSaid] = useState<NoteEffect | null>(null);
  const sending = useRef(false);
  const back = () => foodHref(start.day, localAt(new Date(), start.tz).day); // the meal's own day, also when midnight has passed

  const set = (part: Partial<Draft>) => setDraft((d) => ({ ...d, ...part }));
  const change = (key: string, to: (i: DraftItem) => DraftItem) =>
    setDraft((d) => ({ ...d, items: d.items.map((i) => (i.key === key ? to(i) : i)) }));
  const add = useCallback((item: DraftItem) => setDraft((d) => ({ ...d, items: [...d.items, item] })), []);

  async function send(request: MealRequest) {
    if (sending.current) return;
    const token = readSession()?.token ?? "";
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      const effect = (await saveMeal(token, request)).note_effect;
      setUnsure(null);
      const typed = request.body.items.some((i) => i.name !== undefined);
      if (effect && (effect.level !== "none" || (typed && effect.hint))) setSaid(effect);
      else router.push(back());
    } catch (e) {
      if (!ended(e, token)) {
        const { status, code } = e instanceof ApiError ? e : new ApiError(0);
        if (status === 0 || (status >= 500 && !code)) setUnsure(request);
        else {
          setUnsure(null);
          setError(REFUSED[code] ?? "This meal couldn't be saved. Please check the foods and amounts.");
        }
      }
    }
    sending.current = false;
    setBusy(false);
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (unsure) return void send(unsure);
    setChecked(true);
    const wrong = draftProblem(draft, limits);
    if (wrong) return setError(wrong);
    void send(mealRequest(draft));
  }

  if (said) {
    const stop = said.level === "red";
    return (
      <div className={css.said}>
        <p>Your meal is saved.</p>
        <div className={stop ? `${css.said} ${css.stop}` : css.said} role={stop ? "alert" : "status"}>
          {[said.text, said.support, said.level === "none" ? said.hint : null].filter(Boolean).map((t) => <p key={t}>{t}</p>)}
        </div>
        <button onClick={() => router.push(stop ? "/" : back())}>{stop ? "Go to Today" : "OK"}</button>
      </div>
    );
  }

  return (
    <form onSubmit={submit} noValidate>
      <fieldset className={css.form} disabled={busy || unsure !== null}>
        {chatText !== null && <p className={css.hint}>You told the coach: {chatText}. List the foods here and this replaces it.</p>}
        <fieldset className={css.slots}>
          <legend>Which meal?</legend>
          <div>
            {SLOTS.map(([k, name]) => (
              <label key={k}><input type="radio" name="slot" checked={draft.slot === k} onChange={() => set({ slot: k })} />{name}</label>
            ))}
          </div>
        </fieldset>
        <div className={css.field}>
          <label htmlFor="time">Time you ate</label>
          <input id="time" type="time" value={draft.time} onChange={(e) => set({ time: e.target.value })} />
        </div>
        <FoodSearch add={add} failed={ended} />
        {draft.items.length > 0 && (
          <ul className={css.items} aria-label="Foods in this meal">
            {draft.items.map((i) => (
              <Item key={i.key} item={i} units={units} wrong={checked ? amountProblem(i, limits) : null}
                change={(to) => change(i.key, to)} remove={() => set({ items: draft.items.filter((x) => x.key !== i.key) })} />
            ))}
          </ul>
        )}
        {draft.kept_note !== null ? (
          <div className={css.does}>
            <p>Your note is kept.</p>
            <button type="button" className="quiet" onClick={() => set({ kept_note: null })}>Remove or replace it</button>
          </div>
        ) : (
          <div className={css.field}>
            <label htmlFor="note">Note (optional)</label>
            <textarea id="note" rows={2} maxLength={NOTE_MAX} value={draft.note} onChange={(e) => set({ note: e.target.value })} />
          </div>
        )}
      </fieldset>
      <div className={css.form} style={{ marginTop: 20 }}>
        {(unsure || error) && <p className={css.error} role="alert">{unsure ? UNSURE : error}</p>}
        <div className={css.does}>
          <button type="submit" disabled={busy}>{busy ? "Saving…" : unsure ? "Try again" : "Save meal"}</button>
          <Link href={back()}>{unsure ? "Go back and check" : "Cancel"}</Link>
        </div>
      </div>
    </form>
  );
}

const WEIGHED = ["raw", "dry", "cooked", "as sold"];

function Item({ item, units, wrong, change, remove }: {
  item: DraftItem; units: string[]; wrong: string | null; change: (to: (i: DraftItem) => DraftItem) => void; remove: () => void;
}) {
  const typed = item.food_id === null;
  const choices = typed ? units.map((u) => [u, u]) : [...(item.portion ? [["portion", `× ${item.portion.label.replace(/^1 /, "")}`]] : []), ["g", "grams"]];
  return (
    <li>
      <p className={css.name}>{item.name}</p>
      <div className={css.amount}>
        <input inputMode="decimal" autoComplete="off" aria-label={`Amount of ${item.name}`} aria-invalid={wrong !== null} value={item.quantity}
          onChange={(e) => change((i) => withQuantity(i, e.target.value))} />
        <select aria-label={`Unit for ${item.name}`} value={item.unit} onChange={(e) => change((i) => withUnit(i, e.target.value))}>
          {typed && <option value="">no unit</option>}
          {choices.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </div>
      {item.assumed && <p className={css.hint}>≈ Our guess. Change it if you had a different amount.</p>}
      {item.unit === "g" && item.weight_is && WEIGHED.includes(item.weight_is) && <p className={css.hint}>Weight {item.weight_is}.</p>}
      {typed && !wrong && <p className={css.hint}>The amount is optional.</p>}
      {wrong && <p className={css.error}>{wrong}</p>}
      <button type="button" className="quiet" onClick={remove} aria-label={`Remove ${item.name}`}>Remove</button>
    </li>
  );
}
