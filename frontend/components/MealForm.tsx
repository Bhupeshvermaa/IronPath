"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { ApiError, saveMeal } from "../lib/api";
import { type Draft, type DraftItem, draftProblem, mealRequest, SLOTS, slotWord } from "../lib/meal";
import { foodHref, localAt } from "../lib/day";
import { readSession } from "../lib/session";
import type { Limits, MealRequest, NoteEffect } from "../lib/types";
import { useSaved } from "../lib/useSaved";
import { FoodSearch } from "./FoodSearch";
import { Info } from "./Info";
import { MealItems } from "./MealItems";
import { NoteMessage } from "./NoteMessage";
import { SaveAsMeal } from "./SaveAsMeal";
import form from "./MealForm.module.css";
import css from "./MealRows.module.css";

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

/** hidden: how many of the saved meal's foods are left out, because the server hides their names (supportive mode). onHead: the meal and time chosen so far, for the page's title. */
export function MealForm({ start, units, limits, chatText, hidden = 0, supportive, onHead, ended }: {
  start: Draft; supportive: boolean; onHead: (slot: string, time: string) => void; hidden?: number; units: string[]; limits: Limits; chatText: string | null; ended: (e: unknown, token: string) => boolean;
}) {
  const router = useRouter();
  const [draft, setDraft] = useState(start);
  const [error, setError] = useState<string | null>(null);
  const [checked, setChecked] = useState(false); // amounts are only marked wrong after the first try to save
  const [busy, setBusy] = useState(false);
  const [unsure, setUnsure] = useState<MealRequest | null>(null); // sent with no answer: only this same request may go again
  const [said, setSaid] = useState<{ effect: NoteEffect; held: boolean } | null>(null); // held: this meal added a hold, which Today shows
  const [keeping, setKeeping] = useState(false); // the form that keeps these foods as a saved meal is open
  const sending = useRef(false);
  useEffect(() => onHead(draft.slot, draft.time), [onHead, draft.slot, draft.time]);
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
      <div className={form.said}>
        <p>Your meal is saved.</p>
        <NoteMessage effect={said.effect} />
        <button onClick={() => router.push(said.held ? "/" : back())}>{said.held ? "Go to Today" : "OK"}</button>
      </div>
    );
  }

  const today = start.day === localAt(new Date(), start.tz).day;
  const fresh = !start.replaces_id && !start.saved_meal_id;
  const locked = busy || unsure !== null;
  return (
    <div className={css.all}>
      {/* Only before anything is written: opening it later would lose it */}
      {fresh && today && !locked && !draft.items.length && !draft.note && <Link className={css.saved} href="/food/saved">Saved meals</Link>}
      <form id="meal" onSubmit={submit} noValidate>
        <fieldset className={form.form} disabled={locked}>
          {chatText !== null && <p className={form.hint}>You told the coach: {chatText}. List the foods here and this replaces it.</p>}
          <fieldset className={form.slots}>
            <legend>Which meal?</legend>
            <div>
              {SLOTS.map(([k, name]) => (
                <label key={k}><input type="radio" name="slot" checked={draft.slot === k} onChange={() => set({ slot: k })} />{name}</label>
              ))}
            </div>
          </fieldset>
          <div className={form.field}>
            <label htmlFor="time">Time you ate</label>
            <input id="time" type="time" value={draft.time} onChange={(e) => set({ time: e.target.value })} />
          </div>
          <FoodSearch add={add} failed={ended} totals={!supportive} />
          {hidden > 0 && (
            <p className={form.hint}>{hidden === 1 ? "One food's name is hidden right now. Add it again if you ate it."
              : `The names of ${hidden} foods are hidden right now. Add them again if you ate them.`}</p>
          )}
          <MealItems items={draft.items} units={units} limits={limits} checked={checked} totals={!supportive} set={setItems} />
          {draft.kept_note !== null ? (
            <div className={form.does}>
              <p>Your note is kept.</p>
              <button type="button" className="quiet" onClick={() => set({ kept_note: null })}>Remove or replace it</button>
            </div>
          ) : (
            <div className={form.field}>
              <label htmlFor="note">Note (optional)</label>
              <textarea id="note" rows={2} maxLength={NOTE_MAX} value={draft.note} onChange={(e) => set({ note: e.target.value })} />
            </div>
          )}
        </fieldset>
      </form>
      {!supportive && (
        <div className={css.notes}>
          <Info>Your own foods and oil or ghee aren&apos;t counted, so the day&apos;s total may be higher.</Info>
          {!start.replaces_id && today && <Info>The Food tab&apos;s total for today updates when you log this.</Info>}
        </div>
      )}
      <SaveAsMeal saving={saving} items={draft.items} limits={limits} locked={locked} open={keeping} setOpen={setKeeping} />
      <div className={css.foot}>
        {(unsure || error) && <p className={form.error} role="alert">{unsure ? UNSURE : error}</p>}
        <div>
          {!keeping && !saving.done && <button type="button" className={`quiet ${css.keep}`} onClick={() => setKeeping(true)} disabled={locked}>Save as a meal</button>}
          <button type="submit" form="meal" className={css.main} disabled={busy || saving.busy}>
            {busy ? "Saving…" : unsure ? "Try again" : start.replaces_id ? "Save changes" : `Log ${draft.slot ? slotWord(draft.slot) : "meal"}`}
          </button>
        </div>
        {unsure && <Link href={back()}>Go back and check</Link>}
      </div>
    </div>
  );
}
