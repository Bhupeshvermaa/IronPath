"use client";

import type { Card } from "../lib/types";
import css from "./ConfirmCard.module.css";
import { CoachTag } from "./Provenance";
import { UpdateNeeded } from "./UpdateNeeded";

const KINDS = ["lift_hold", "confirm_clearance", "resolve_constraint", "remove_diet_rule", "end_supportive_mode", "change_goal", "change_equipment"];

/** One change the coach offers, in the server's words. Nothing changes until Confirm, and only the card's id is sent: the server stored what it does.
 *  A card this version doesn't know, or that came without its words, can't be confirmed here. */
export function ConfirmCard({ card, busy, yes, no }: { card: Card; busy: boolean; yes: () => void; no: () => void }) {
  if (!KINDS.includes(card.kind) || !card.summary) return <UpdateNeeded title="The coach is asking" />;
  return (
    <section className={css.offer} aria-label="The coach is asking">
      <div><CoachTag /></div>
      <p className={css.words}>{card.summary}</p>
      <div className={css.does}>
        <button onClick={yes} disabled={busy}>Confirm</button>
        <button className={`quiet ${css.no}`} onClick={no} disabled={busy}>Not now</button>
      </div>
    </section>
  );
}
