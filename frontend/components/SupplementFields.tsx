"use client";

import { useRef, useState } from "react";
import { addSupplement, type Draft, EMPTY, HOW_OFTEN, MOST_SUPPLEMENTS, openDraft, type Supplement, supplementWords, UNITS } from "../lib/setup";
import css from "./FoodStageForm.module.css";
import form from "./MealForm.module.css";

/** Supplements taken now (part of step 4). draft: the one being typed; the form can't be saved while it is open. told: names from chat, read-only. */
export function SupplementFields({ taken, set, draft, type, told }: {
  taken: Supplement[]; set: (s: Supplement[]) => void; draft: Draft | null; type: (d: Draft | null) => void; told: string[];
}) {
  const [wrong, setWrong] = useState<string | null>(null);
  const [opened, setOpened] = useState(false); // then the button takes the focus back when the fields close
  const start = useRef<HTMLButtonElement>(null);
  const open = (d: Draft) => { type(d); setOpened(true); setWrong(null); };
  const close = () => { type(null); setWrong(null); };
  const add = (d: Draft) => {
    const now = addSupplement(taken, d);
    if (typeof now === "string") setWrong(now);
    else { set(now); close(); }
  };
  const box = (d: Draft, k: "what" | "name" | "dose", label: string, more: { hint?: string; inputMode?: "decimal"; autoFocus?: boolean } = {}) => {
    const { hint, ...rest } = more;
    return (
      <div className={form.field}>
        <label htmlFor={`supplement-${k}`}>{label}</label>
        <input id={`supplement-${k}`} autoComplete="off" value={d[k]} aria-describedby={hint && `supplement-${k}-hint`} onChange={(e) => { type({ ...d, [k]: e.target.value }); setWrong(null); }}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(d); } }} {...rest} />
        {hint && <p id={`supplement-${k}-hint`} className={form.hint}>{hint}</p>}
      </div>
    );
  };
  const choose = (d: Draft, k: "unit" | "often", label: string, choices: [string, string][]) => (
    <div className={form.field}>
      <label htmlFor={`supplement-${k}`}>{label}</label>
      <select id={`supplement-${k}`} className={form.pick} value={d[k]} onChange={(e) => { type({ ...d, [k]: e.target.value }); setWrong(null); }}>
        <option value="">Choose</option>
        {choices.map(([value, said]) => <option key={value} value={value}>{said}</option>)}
      </select>
    </div>
  );
  return (
    <fieldset className={css.taking}>
      <legend>Any supplements you take now? (optional)</legend>
      {taken.length > 0 && (
        <ul className={css.foods} aria-label="Supplements you take">
          {taken.map((s) => (
            <li key={s.product_name} className={css.taken}>
              <span>{supplementWords(s)}</span>
              {!draft && (
                <div>
                  <button type="button" className="quiet" aria-label={`Change ${s.product_name}`} onClick={() => open(openDraft(s))}>Change</button>
                  <button type="button" className="quiet" aria-label={`Remove ${s.product_name}`} onClick={() => { set(taken.filter((x) => x !== s)); setWrong(null); start.current?.focus(); }}>Remove</button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {draft ? (
        <>
          <p className={form.hint}>Copy the dose from the label. Only supplements here, not medicines.</p>
          {box(draft, "what", "What is it?", { hint: "For example: whey protein, creatine, vitamin D3", autoFocus: true })}
          {box(draft, "name", "Name on the label (optional)")}
          <div className={css.dose}>
            {box(draft, "dose", "Dose each time", { inputMode: "decimal" })}
            {choose(draft, "unit", "Unit", Object.entries(UNITS).map(([k, [, many]]) => [k, many]))}
          </div>
          {choose(draft, "often", "How often?", Object.entries(HOW_OFTEN))}
          {wrong && <p className={form.error} role="alert">{wrong}</p>}
          <div className={form.does}>
            <button type="button" className="quiet" onClick={() => add(draft)}>{draft.was === null ? "Add this supplement" : "Change this supplement"}</button>
            <button type="button" className="quiet" onClick={close}>Cancel</button>
          </div>
        </>
      ) : (
        <>
          <button ref={start} type="button" className={`quiet ${form.takeOut}`} autoFocus={opened}
            onClick={() => (taken.length < MOST_SUPPLEMENTS ? open(EMPTY) : setWrong(`You can add up to ${MOST_SUPPLEMENTS}. Tell the coach about the others in chat.`))}>Add a supplement</button>
          {wrong && <p className={form.error} role="alert">{wrong}</p>}
        </>
      )}
      {told.length > 0 && <p className={form.hint}>You told the coach you take: {told.join(", ")}. To set a dose, add it here under the same name.</p>}
    </fieldset>
  );
}
