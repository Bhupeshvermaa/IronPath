"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { addFood, ALLERGENS, ASK_COACH, BUDGETS, COOKS, DIETS, type Draft, type Food, type FoodAnswers, fromChat, IN_CHAT, MEALS, readFood, toggled, toldSupplements, VEG_DAYS_FOR, WEEKDAYS } from "../lib/setup";
import card from "./card.module.css";
import css from "./FoodStageForm.module.css";
import form from "./MealForm.module.css";
import { SupplementFields } from "./SupplementFields";

/** Stage 4. Nothing is preselected on a first visit. food: what is saved, which may only come from chat. done: this step was answered before,
 *  so no allergies means "No"; before that it only means nobody asked.
 *  quiet: supportive mode, where supplements told in chat are not listed: one could be a diet pill. */
export function FoodStageForm({ food, done, quiet, error, busy, save, cancel }: {
  food: Food | null; done: boolean; quiet: boolean; error: string | null; busy: boolean; save: (answers: FoodAnswers) => void; cancel?: () => void;
}) {
  const [diet, setDiet] = useState(food?.diet_pattern ?? "");
  const [vegDays, setVegDays] = useState(food?.weekday_rules[0]?.weekdays ?? []);
  const [has, setHas] = useState<boolean | null>(food?.allergies.length ? true : done ? false : null);
  const [allergies, setAllergies] = useState(food?.allergies ?? []);
  const [allergy, setAllergy] = useState(""); // typed, not added yet
  const [excluded, setExcluded] = useState(food?.excluded_foods ?? []);
  const [other, setOther] = useState("");
  const [cooks, setCooks] = useState(food?.who_cooks ?? null);
  const [meals, setMeals] = useState(food?.meals_per_day ?? null);
  const [budget, setBudget] = useState(food?.food_budget ?? null);
  const [supplements, setSupplements] = useState(food?.supplements ?? []);
  const [draft, setDraft] = useState<Draft | null>(null); // a supplement being typed
  const [wrong, setWrong] = useState<string | null>(null);
  const said = wrong ?? error;
  const chat = food ? fromChat(food) : [];
  const typed = allergies.filter((a) => !Object.hasOwn(ALLERGENS, a));
  return (
    <form className={form.form} aria-label="Your food" noValidate onSubmit={(e) => {
      e.preventDefault();
      const answers = readFood({ diet, vegDays, has, allergies, allergy, excluded, other, cooks, meals, budget, supplements, draft });
      setWrong(typeof answers === "string" ? answers : null);
      if (typeof answers !== "string") save(answers);
    }}>
      <Pick name="diet" asks="How do you usually eat?" choices={DIETS} now={diet} set={setDiet} />
      {VEG_DAYS_FOR.includes(diet) && (
        <fieldset className={`${form.slots} ${css.days}`} aria-describedby="veg-hint">
          <legend>Vegetarian on some days? (optional)</legend>
          <p id="veg-hint" className={form.hint}>The coach suggests only vegetarian food on these days.</p>
          <div>
            {WEEKDAYS.map((day, i) => (
              <label key={day}><input type="checkbox" aria-label={day} checked={vegDays.includes(i + 1)} onChange={() => setVegDays(toggled(vegDays, i + 1))} />{day.slice(0, 3)}</label>
            ))}
          </div>
        </fieldset>
      )}
      <div className={css.group}>
        <Pick name="allergies" asks="Any food allergies?" choices={{ no: "No", yes: "Yes" }} now={has === null ? "" : has ? "yes" : "no"} set={(k) => setHas(k === "yes")} />
        {has === false && Boolean(food?.allergies.length) && <p className={form.hint}>Saving this takes these allergies off your answers: {food!.allergies.join(", ")}.</p>}
        {has && (
          <>
            <fieldset className={form.slots}>
              <legend>Which ones?</legend>
              <div>
                {Object.entries(ALLERGENS).map(([k, name]) => <label key={k}><input type="checkbox" checked={allergies.includes(k)} onChange={() => setAllergies(toggled(allergies, k))} />{name}</label>)}
              </div>
            </fieldset>
            <AddFood id="allergy" label="Another allergy" button="Add allergy" foods={allergies} shown={typed} set={setAllergies} typed={allergy} type={setAllergy} />
            {typed.length > 0 && <p className={form.hint}>Check the spelling: the coach looks out for {typed.length === 1 ? "this word" : "these words"}.</p>}
          </>
        )}
      </div>
      <AddFood id="other" label="Any foods you don't eat? (optional)" button="Add food" foods={excluded} shown={excluded} set={setExcluded} typed={other} type={setOther} />
      {chat.length > 0 && (
        <div className={form.hint}>
          <p>The coach also knows this from your chat, and keeps to it whatever you answer here:</p>
          {chat.map((line) => <p key={line}>{line}</p>)}
          <p>To take something off, tell the coach.</p>
        </div>
      )}
      <Pick name="cooks" asks="Who cooks most of your meals? (optional)" choices={COOKS} now={cooks ?? ""} set={setCooks} />
      <fieldset className={`${form.slots} ${css.small}`}>
        <legend>How many meals a day? (optional)</legend>
        <div>{MEALS.map((n) => <label key={n}><input type="radio" name="meals" checked={meals === n} onChange={() => setMeals(n)} />{n}</label>)}</div>
      </fieldset>
      <Pick name="budget" asks="Food budget (optional)" choices={BUDGETS} now={budget ?? ""} set={setBudget} />
      <SupplementFields taken={supplements} set={setSupplements} draft={draft} type={(d) => { setDraft(d); setWrong(null); }} told={food && !quiet ? toldSupplements(food, supplements) : []} />
      {said && <div className={form.error} role="alert"><p>{said}</p>{said === IN_CHAT && <Link className={card.open} href={ASK_COACH}>Open the coach</Link>}</div>}
      <div className={form.does}>
        <button type="submit" disabled={busy}>Save</button>
        {cancel && <button type="button" className="quiet" disabled={busy} onClick={cancel}>Keep it as it was</button>}
      </div>
    </form>
  );
}

function Pick({ name, asks, choices, now, set }: { name: string; asks: string; choices: Record<string, string>; now: string; set: (k: string) => void }) {
  return (
    <fieldset className={form.slots}>
      <legend>{asks}</legend>
      <div>{Object.entries(choices).map(([k, words]) => <label key={k}><input type="radio" name={name} checked={now === k} onChange={() => set(k)} />{words}</label>)}</div>
    </fieldset>
  );
}

/** One food at a time. foods: all of them, tiles included; shown: the ones with no tile. */
function AddFood({ id, label, button, foods, shown, set, typed, type }: {
  id: string; label: string; button: string; foods: string[]; shown: string[]; set: (foods: string[]) => void; typed: string; type: (text: string) => void;
}) {
  const box = useRef<HTMLInputElement>(null);
  const [wrong, setWrong] = useState<string | null>(null);
  const add = () => {
    const now = addFood(foods, typed);
    setWrong(typeof now === "string" ? now : null);
    if (typeof now !== "string") { set(now); type(""); }
    box.current?.focus();
  };
  return (
    <div className={css.add}>
      <label htmlFor={id}>{label}</label>
      <div className={css.row}>
        <input id={id} ref={box} autoComplete="off" autoCapitalize="none" value={typed} onChange={(e) => { type(e.target.value); setWrong(null); }}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }} />
        <button type="button" className="quiet" onClick={add}>{button}</button>
      </div>
      {wrong && <p className={form.error} role="alert">{wrong}</p>}
      {shown.length > 0 && (
        <ul className={css.foods} aria-label={button === "Add food" ? "Foods you don't eat" : "Other allergies"}>
          {shown.map((f) => (
            <li key={f}><span>{f}</span><button type="button" className="quiet" aria-label={`Remove ${f}`} onClick={() => { set(foods.filter((x) => x !== f)); box.current?.focus(); }}>Remove</button></li>
          ))}
        </ul>
      )}
    </div>
  );
}
