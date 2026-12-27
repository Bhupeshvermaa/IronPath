import type { Coach } from "../lib/types";
import css from "./card.module.css";
import { UpdateNeeded } from "./UpdateNeeded";

const TITLE = "Coach note";
const TYPES = ["referral", "swap", "easy_cardio", "session"];

/** The server chooses the note and writes every sentence. Nothing here is worked out, and an unknown note is never shown. */
export function CoachNoteCard({ coach }: { coach?: Coach }) {
  if (coach?.state === "empty" && coach.note === null) return null;
  const note = coach?.state === "ready" ? coach.note : null;
  const next = (note?.type === "session" && note.next) || [];
  if (!note || !TYPES.includes(note.type) || !note.lines?.length || !next.every((n) => n.line)) return <UpdateNeeded title={TITLE} />;
  return (
    <section className={`${css.card} ${css.titled} ${css.coach}`} aria-label={TITLE}>
      <h2>{TITLE}</h2>
      {note.lines.map((l, i) => <p key={l} className={i === 0 ? css.main : css.line}>{l}</p>)}
      {next.length > 0 && (
        <details className={css.more}>
          <summary>Next time ({next.length} {next.length === 1 ? "exercise" : "exercises"})</summary>
          <ul className={css.list}>{next.map((n, i) => <li key={i}>{n.line}</li>)}</ul>
        </details>
      )}
    </section>
  );
}
