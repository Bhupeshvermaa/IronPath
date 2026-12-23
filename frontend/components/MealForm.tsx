"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useRef, useState } from "react";
import { ApiError, saveMeal } from "../lib/api";
import { type Draft, type DraftItem, draftProblem, mealRequest, SLOTS } from "../lib/meal";
import { foodHref, localAt } from "../lib/day";
import { readSession } from "../lib/session";
import type { Limits, MealRequest, NoteEffect } from "../lib/types";
import { useSaved } from "../lib/useSaved";
import { FoodSearch } from "./FoodSearch";
import { MealItems } from "./MealItems";
import { NoteMessage } from "./NoteMessage";
import { SaveAsMeal } from "./SaveAsMeal";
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

/** hidden: how many of the saved meal's foods are left out, because the server hides their names (supportive mode). */
export function MealForm({ start, units, limits, chatText, hidden = 0, ended }: {
  start: Draft; hidden?: number; units: string[]; limits: Limits; chatText: string | null; ended: (e: unknown, token: string) => boolean;
}) {
  const router = useRouter();
  const [draft, setDraft] = useState(start);
  const [error, setError] = useState<string | null>(null);
  const [checked, setChecked] = useState(false); // amounts are only marked wrong after the first try to save
  const [busy, setBusy] = useState(false);
  const [unsure, setUnsure] = useState<MealRequest | null>(null); // sent with no answer: only this same request may go again
  const [said, setSaid] = useState<{ effect: NoteEffect; held: boolean } | null>(null); // held: this meal added a hold, which Today shows
  const sending = useRef(false);
  const back = () => foodHref(start.day, localAt(new Date(), start.tz).day); // the meal's own day, also when midnight has passed

  const set = (part: Partial<Draft>) => setDraft((d) => ({ ...d, ...part }));
  const setItems = (to: (items: DraftItem[]) => DraftItem[]) => setDraft((d) => ({ ...d, items: to(d.items) }));
  // A new meal counts as a use of the saved meal made from it, and the server reads that name again. An edited one keeps its own link.
  const saving = useSaved(ended, (id) => setDraft((d) => (d.replaces_id ? d : { ...d, saved_meal_id: id })));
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
      // Names the user wrote, a saved meal's own included, can bring a pointer to the coach
      const named = request.body.items.some((i) => i.name !== undefined) || request.body.saved_meal_id !== undefined;
      const waiting = saving.done?.note_effect ?? null; // said when it was kept as a saved meal, and not dismissed yet
      if (effect && (effect.level !== "none" || (named && effect.hint))) setSaid({ effect, held: effect.level === "red" });
      else if (waiting) setSaid({ effect: waiting, held: false });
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
    if (saving.busy) return;
    if (unsure) return void send(unsure);
    setChecked(true);
    const wrong = draftProblem(draft, limits);
    if (wrong) return setError(wrong);
    void send(mealRequest(draft));
  }

  if (said) {
    return (
      <div className={css.said}>
        <p>Your meal is saved.</p>
        <NoteMessage effect={said.effect} />
        <button onClick={() => router.push(said.held ? "/" : back())}>{said.held ? "Go to Today" : "OK"}</button>
      </div>
    );
  }

  return (
    <>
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
        {hidden > 0 && (
          <p className={css.hint}>{hidden === 1 ? "One food's name is hidden right now. Add it again if you ate it."
            : `The names of ${hidden} foods are hidden right now. Add them again if you ate them.`}</p>
        )}
        <MealItems items={draft.items} units={units} limits={limits} checked={checked} set={setItems} />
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
          <button type="submit" disabled={busy || saving.busy}>{busy ? "Saving…" : unsure ? "Try again" : "Save meal"}</button>
          <Link href={back()}>{unsure ? "Go back and check" : "Cancel"}</Link>
        </div>
      </div>
    </form>
    <SaveAsMeal saving={saving} items={draft.items} limits={limits} locked={busy || unsure !== null} />
    </>
  );
}
