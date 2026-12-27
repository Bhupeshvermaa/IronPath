import Link from "next/link";
import { slotName } from "../lib/meal";
import type { Uncounted } from "../lib/types";
import css from "./NotCounted.module.css";

/** What the day's total leaves out, with the server's reason. canEdit: the meals the form can open. */
export function NotCounted({ list, day, canEdit }: { list: Uncounted[]; day: string; canEdit: (meal: string) => boolean }) {
  return (
    <section className={css.card} aria-labelledby="uncounted">
      <h2 id="uncounted">Not counted ({list.length})</h2>
      <ul aria-label="Not counted">
        {list.map((u) => {
          const chat = u.type === "meal";
          const [name, does] = [chat ? (u.name ? `“${u.name}”` : "A meal") : (u.name ?? "A food"), chat ? "Add amounts" : "Edit"];
          return (
            <li key={u.ref}>
              <div><p className={css.name}>{name}</p><p className={css.why}>{slotName(u.meal_slot)}. {u.why}</p></div>
              {canEdit(u.meal_ref) && <Link href={`/food/log?day=${day}&edit=${u.meal_ref}`} aria-label={`${does}: ${name}`}>{does}</Link>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
