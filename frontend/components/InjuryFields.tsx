"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { addInjury, ASK_COACH, dateWords, EMPTY_INJURY, type Injury, injuryKey, type InjuryDraft, injuryWords, isSevere, MOST_INJURIES, MOVES, openInjury, PAIN_CHANGES_FROM, REGIONS, scoresOf, SEVERE, toggled } from "../lib/setup";
import card from "./card.module.css";
import food from "./FoodStageForm.module.css";
import css from "./HealthStageForm.module.css";
import form from "./MealForm.module.css";

/** Injuries and pain now (part of step 5). draft: the one being typed; the step can't go on while it is open. */
export function InjuryFields({ list, set, draft, type }: { list: Injury[]; set: (i: Injury[]) => void; draft: InjuryDraft | null; type: (d: InjuryDraft | null) => void }) {
  const [wrong, setWrong] = useState<string | null>(null);
  const [opened, setOpened] = useState(false); // then the button takes the focus back when the fields close
  const start = useRef<HTMLButtonElement>(null);
  const date = useRef<HTMLInputElement>(null);
  const put = (d: InjuryDraft | null) => { type(d); setWrong(null); };
  const open = (d: InjuryDraft) => { put(d); setOpened(true); };
  const add = (d: InjuryDraft) => {
    // A half typed date reads as empty, and would be lost unseen.
    const now = date.current?.validity.badInput ? "Finish the start date, or clear it." : addInjury(list, d);
    if (typeof now === "string") setWrong(now);
    else { set(now); put(null); }
  };
  const mild = draft?.kind === "pain" && draft.score !== null && draft.score < PAIN_CHANGES_FROM;
  return (
    <div className={food.group}>
      {list.length > 0 && (
        <ul className={food.foods} aria-label="Your injuries and pain">
          {list.map((i) => (
            <li key={injuryKey(i)} className={food.taken}>
              <span>{injuryWords(i)}{i.onset_date && `, since ${dateWords(i.onset_date)}`}</span>
              {!draft && (
                <div>
                  <button type="button" className="quiet" aria-label={`Change ${injuryKey(i)}`} onClick={() => open(openInjury(i))}>Change</button>
                  <button type="button" className="quiet" aria-label={`Remove ${injuryKey(i)}`} onClick={() => { set(list.filter((x) => x !== i)); setWrong(null); start.current?.focus(); }}>Remove</button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {draft ? (
        <>
          <div className={form.field}>
            <label htmlFor="injury-region">Where is it?</label>
            <select id="injury-region" className={form.pick} autoFocus value={draft.region} aria-describedby="injury-elsewhere" onChange={(e) => put({ ...draft, region: e.target.value })}>
              <option value="">Choose</option>
              {Object.entries(REGIONS).map(([k, name]) => <option key={k} value={k}>{name}</option>)}
            </select>
            <p id="injury-elsewhere" className={form.hint}>Somewhere else, like your chest, head or belly? Tell the coach instead. What you answered in this step is not kept when you leave the page.</p>
            <div><Link className={card.open} href={ASK_COACH}>Open the coach</Link></div>
          </div>
          <fieldset className={form.slots}>
            <legend>What is it?</legend>
            <div>
              {[["pain", "Pain"], ["injury", "An injury"]].map(([k, name]) => (
                <label key={k}><input type="radio" name="injury-kind" checked={draft.kind === k} onChange={() => put({ ...draft, kind: k, score: k === "pain" && draft.score === 0 ? null : draft.score })} />{name}</label>
              ))}
            </div>
          </fieldset>
          {draft.kind && (
            <fieldset className={`${form.slots} ${food.small}`}>
              <legend>How bad is the pain now? {draft.kind === "pain" ? "1 is very mild" : "0 is none"}, 10 is the worst.</legend>
              <div>{scoresOf(draft.kind).map((n) => <label key={n}><input type="radio" name="injury-score" checked={draft.score === n} onChange={() => put({ ...draft, score: n })} />{n}</label>)}</div>
            </fieldset>
          )}
          {isSevere(draft.score) ? (
            <div className={form.error} role="alert"><p>{SEVERE}</p><Link className={card.open} href={ASK_COACH}>Open the coach</Link></div>
          ) : (
            <>
              <fieldset className={form.slots} aria-describedby="injury-moves">
                <legend>Which movements bring it on? (optional)</legend>
                <p id="injury-moves" className={form.hint}>
                  Tick every one that hurts: your plan leaves those out. Not sure? Leave them empty{mild ? ". Mild pain alone doesn't change your plan." : ", and it leaves out the exercises that load this area."}
                </p>
                <div>{Object.entries(MOVES).map(([k, name]) => <label key={k}><input type="checkbox" checked={draft.moves.includes(k)} onChange={() => put({ ...draft, moves: toggled(draft.moves, k) })} />{name}</label>)}</div>
              </fieldset>
              <div className={form.field}>
                <label htmlFor="injury-since">When did it start? (optional)</label>
                <input id="injury-since" ref={date} type="date" value={draft.since} aria-describedby="injury-about" onChange={(e) => put({ ...draft, since: e.target.value })} />
                <p id="injury-about" className={form.hint}>A rough date is fine.</p>
              </div>
            </>
          )}
          {wrong && <p className={form.error} role="alert">{wrong}</p>}
          <div className={form.does}>
            {!isSevere(draft.score) && <button type="button" className="quiet" onClick={() => add(draft)}>{draft.was === null ? "Add this" : "Change this"}</button>}
            <button type="button" className="quiet" onClick={() => put(null)}>Cancel</button>
          </div>
        </>
      ) : (
        <>
          <button ref={start} type="button" className={`quiet ${css.start}`} autoFocus={opened}
            onClick={() => (list.length < MOST_INJURIES ? open(EMPTY_INJURY) : setWrong(`You can add up to ${MOST_INJURIES}. Tell the coach about the others in chat.`))}>Add an injury or pain</button>
          {wrong && <p className={form.error} role="alert">{wrong}</p>}
        </>
      )}
    </div>
  );
}
