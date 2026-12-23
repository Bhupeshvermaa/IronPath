import type { NoteEffect } from "../lib/types";
import css from "./MealForm.module.css";

/** What the server says about a meal that was just saved: a hold, support, or a pointer to the coach. Only its own words. */
export function NoteMessage({ effect }: { effect: NoteEffect }) {
  const stop = effect.level === "red";
  return (
    <div className={stop ? `${css.said} ${css.stop}` : css.said} role={stop ? "alert" : "status"}>
      {[effect.text, effect.support, effect.level === "none" ? effect.hint : null].filter(Boolean).map((t) => <p key={t}>{t}</p>)}
    </div>
  );
}
