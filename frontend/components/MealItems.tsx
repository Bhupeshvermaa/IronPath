import { amountProblem, type DraftItem, withQuantity, withUnit } from "../lib/meal";
import type { Limits } from "../lib/types";
import css from "./MealForm.module.css";

/** The foods being written, with their amounts. checked: amounts are only marked wrong after the first try to save. */
export function MealItems({ items, units, limits, checked, set }: {
  items: DraftItem[]; units: string[]; limits: Limits; checked: boolean; set: (to: (items: DraftItem[]) => DraftItem[]) => void;
}) {
  if (!items.length) return null;
  return (
    <ul className={css.items} aria-label="Foods in this meal">
      {items.map((i) => (
        <Item key={i.key} item={i} units={units} wrong={checked ? amountProblem(i, limits) : null}
          change={(to) => set((all) => all.map((x) => (x.key === i.key ? to(x) : x)))} remove={() => set((all) => all.filter((x) => x.key !== i.key))} />
      ))}
    </ul>
  );
}

const WEIGHED = ["raw", "dry", "cooked", "as sold"];

function Item({ item, units, wrong, change, remove }: {
  item: DraftItem; units: string[]; wrong: string | null; change: (to: (i: DraftItem) => DraftItem) => void; remove: () => void;
}) {
  const typed = item.food_id === null;
  const choices = typed ? units.map((u) => [u, u]) : [...(item.portion ? [["portion", `× ${item.portion.label.replace(/^1 /, "")}`]] : []), ["g", "grams"]];
  return (
    <li>
      <p className={css.name}>{item.name}</p>
      <div className={css.amount}>
        <input inputMode="decimal" autoComplete="off" aria-label={`Amount of ${item.name}`} aria-invalid={wrong !== null} value={item.quantity}
          onChange={(e) => change((i) => withQuantity(i, e.target.value))} />
        <select aria-label={`Unit for ${item.name}`} value={item.unit} onChange={(e) => change((i) => withUnit(i, e.target.value))}>
          {typed && <option value="">no unit</option>}
          {choices.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </div>
      {item.assumed && <p className={css.assumed}>≈ Our guess. Change it if you had a different amount.</p>}
      {item.unit === "g" && item.weight_is && WEIGHED.includes(item.weight_is) && <p className={css.hint}>Weight {item.weight_is}.</p>}
      {typed && !wrong && <p className={css.hint}>The amount is optional.</p>}
      {wrong && <p className={css.error}>{wrong}</p>}
      <button type="button" className="quiet" onClick={remove} aria-label={`Remove ${item.name}`}>Remove</button>
    </li>
  );
}
