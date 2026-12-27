import { amountProblem, type DraftItem, isAmount, stepped, withQuantity, withUnit } from "../lib/meal";
import type { Limits } from "../lib/types";
import form from "./MealForm.module.css";
import css from "./MealRows.module.css";

/** The foods being written, with their amounts. checked: amounts are only marked wrong after the first try to save. totals: false in supportive mode, where nothing is said about them. */
export function MealItems({ items, units, limits, checked, totals, set }: {
  items: DraftItem[]; units: string[]; limits: Limits; checked: boolean; totals: boolean; set: (to: (items: DraftItem[]) => DraftItem[]) => void;
}) {
  if (!items.length) return null;
  return (
    <section className={css.basket}>
      <h2>In this meal ({items.length})</h2>
      <ul className={css.rows} aria-label="Foods in this meal">
        {items.map((i) => (
          <Item key={i.key} item={i} units={units} limits={limits} wrong={checked ? amountProblem(i, limits) : null} totals={totals}
            change={(to) => set((all) => all.map((x) => (x.key === i.key ? to(x) : x)))} remove={() => set((all) => all.filter((x) => x.key !== i.key))} />
        ))}
      </ul>
    </section>
  );
}

const WEIGHED = ["raw", "dry", "cooked", "as sold"];

function Item({ item, units, limits, wrong, totals, change, remove }: {
  item: DraftItem; units: string[]; limits: Limits; wrong: string | null; totals: boolean; change: (to: (i: DraftItem) => DraftItem) => void; remove: () => void;
}) {
  const typed = item.food_id === null;
  const choices = typed ? units.map((u) => [u, u]) : [...(item.portion ? [["portion", `× ${item.portion.label.replace(/^1 /, "")}`]] : []), ["g", "grams"]];
  const source = typed ? (totals ? "Your own food: not counted in totals" : "Your own food") : item.assumed ? "assumed, change it if you know" : item.quantity.trim() ? "You set this" : null;
  const plain = typed && !item.unit && !item.quantity; // no amount box or buttons that could do nothing yet
  const step = (by: 1 | -1) => (
    <button type="button" aria-label={`${by < 0 ? "Less" : "More"} ${item.name}`} disabled={stepped(item, by, limits) === null}
      onClick={() => change((i) => { const to = stepped(i, by, limits); return to === null ? i : withQuantity(i, to); })}>{by < 0 ? "−" : "+"}</button>
  );
  return (
    <li>
      <div className={css.row}>
        <div className={css.what}>
          <p className={css.name}>{item.name}</p>
          {source && <p className={item.assumed ? css.guess : css.source}>{source}</p>}
        </div>
        {!plain && step(-1)}
        {!plain && <div className={item.assumed ? `${css.amount} ${css.guessed}` : css.amount}>
          {item.assumed && <span aria-hidden="true">≈</span>}
          <input inputMode="decimal" autoComplete="off" aria-label={`Amount of ${item.name}`} aria-invalid={wrong !== null} value={item.quantity}
            onChange={(e) => { if (isAmount(e.target.value)) change((i) => withQuantity(i, e.target.value)); }} />
        </div>}
        {!plain && step(1)}
      </div>
      <div className={css.more}>
        <select aria-label={`Unit for ${item.name}`} value={item.unit} onChange={(e) => change((i) => withUnit(i, e.target.value))}>
          {typed && <option value="">no amount</option>}
          {choices.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <button type="button" className="quiet" onClick={remove} aria-label={`Remove ${item.name}`}>Remove</button>
      </div>
      {item.unit === "g" && item.weight_is && WEIGHED.includes(item.weight_is) && <p className={css.source}>Weight {item.weight_is}.</p>}
      {typed && !item.unit && !wrong && <p className={css.source}>The amount is optional. Choose a unit to add one.</p>}
      {wrong && <p className={form.error}>{wrong}</p>}
    </li>
  );
}
