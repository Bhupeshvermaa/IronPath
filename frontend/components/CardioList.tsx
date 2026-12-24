"use client";

import { type ReactNode, useState } from "react";
import { cardioBody, type CardioSaid, cardioWords, NO_CARDIO, typedCardio, ACTIVITIES } from "../lib/cardio";
import { dismiss, newOp, type Op, type Queue } from "../lib/queue";
import { MARK, painLevel, type ShownCardio, stopFor } from "../lib/sets";
import type { PainRules } from "../lib/types";
import card from "./card.module.css";
import { CardioForm } from "./CardioForm";

type Open = { id: string | null; what: "form" | "delete" };

/** The cardio of the open workout, or with sid ALONE what was done outside one. It is a fact, so it can be added while training is paused too: then the server's words say why nothing changes.
 *  days: the entries under a heading for each day, instead of one list. about: what to say below an entry. fixed: it can't be changed here. */
export function CardioList({ user, sid, entries, queue, rules, blocked, still, tz, save, days, about, fixed = () => false }: {
  user: string; sid: string; entries: ShownCardio[]; queue: Queue; rules: PainRules; blocked: boolean; still: boolean; tz: string; save: (op: Op, words: string) => boolean;
  days?: { key: string; name: string; entries: ShownCardio[] }[]; about?: (c: ShownCardio) => ReactNode; fixed?: (c: ShownCardio) => boolean;
}) {
  const [open, setOpen] = useState<Open | null>(null);
  const notice = queue.said.find((m) => m.level === "notice" && m.sid === sid);

  function store(said: CardioSaid, old?: ShownCardio) {
    const op: Op = {
      ...newOp(sid, { kind: "cardio", body: cardioBody(said, sid, old?.id) }), stop: stopFor(said.pain, rules, old), number: rules.emergency_number,
      ...(old?.notes && old.notes === said.notes && { heard: true as const }),
    };
    const ok = save(op, old ? "Cardio changed." : "Cardio saved.");
    if (ok) setOpen(null);
    return ok;
  }
  const row = (c: ShownCardio) => {
    const here = !still && open?.id === c.id ? open : null;
    const words = cardioWords(c);
    const known = ACTIVITIES.some(([value]) => value === c.modality);
    return (
      <li key={c.id}>
        <p>{words}</p>
        {about?.(c)}
        <p className={card.mark}>{MARK[c.mark]}</p>
        {!blocked && painLevel(c, rules) === "swap" && (
          <p role="status">{rules.relief_text}{c.mark === "device" && " Which exercises to leave out is checked once this is sent."}</p>
        )}
        {here?.what === "form" ? (
          <CardioForm rules={rules} tz={tz} start={typedCardio(c, tz)} old={c} name="Save change" cancel={() => setOpen(null)} save={(said) => store(said, c)} />
        ) : here ? (
          <div key="asking" className={card.does} role="group" aria-label="Delete this cardio?">
            <p>Delete this cardio?{c.pain && " The pain you told with it is deleted too."}{(painLevel(c, rules) === "red" || (c.notes && blocked)) && " A pause on your training stays until a doctor has checked you."}</p>
            <button key="keep" className="quiet" onClick={() => setOpen(null)}>Keep it</button>
            <button key="yes" onClick={() => save(newOp(sid, { kind: "cardio_delete", cardio_id: c.id }), "Cardio deleted.") && setOpen(null)}>Yes, delete</button>
          </div>
        ) : !still && !fixed(c) && c.mark !== "attention" && (
          <div key="does" className={card.does}>
            {known && <button className="quiet" aria-label={`Edit ${words}`} onClick={() => setOpen({ id: c.id, what: "form" })}>Edit</button>}
            <button className="quiet" aria-label={`Delete ${words}`} onClick={() => setOpen({ id: c.id, what: "delete" })}>Delete</button>
          </div>
        )}
      </li>
    );
  };
  if (still && !entries.length) return null;
  return (
    <section className={card.card} aria-label="Cardio">
      <h2>Cardio</h2>
      {notice && (
        <div className={card.does} role="status">
          <p>{notice.text}</p>
          <button className="quiet" onClick={() => dismiss(user, notice.id)}>OK</button>
        </div>
      )}
      <div className={card.plain}>
        {!days && entries.length > 0 && <ul aria-label="Cardio logged">{entries.map(row)}</ul>}
        {!still && (open?.id === null ? (
          <CardioForm rules={rules} tz={tz} start={NO_CARDIO} name="Save cardio" cancel={() => setOpen(null)} save={(said) => store(said)} />
        ) : (
          <div><button className="quiet" onClick={() => setOpen({ id: null, what: "form" })}>{blocked ? "Add cardio you already did" : "Add cardio"}</button></div>
        ))}
        {days?.map((d) => <div key={d.key} className={card.day}><h3>{d.name}</h3><ul aria-label={`Cardio, ${d.name}`}>{d.entries.map(row)}</ul></div>)}
      </div>
    </section>
  );
}
