import Link from "next/link";
import { type CountedFood, type Food, NUTRIENTS, type Range, type SupportiveFood } from "../lib/types";
import type { ReactNode } from "react";
import css from "./card.module.css";
import { CoachTag, Estimate } from "./Provenance";
import { UpdateNeeded } from "./UpdateNeeded";

const TARGET_STATES = ["all", "calories_only", "paused", "not_started"];
const n = (x: number) => x.toLocaleString("en-IN");
const about = (r: Range, unit: string) => <><Estimate>{`≈ ${n(r.value)} ${unit}`}</Estimate><span className={css.range}>{` (${n(r.low)} to ${n(r.high)})`}</span></>;
const meals = (count: number) => (count === 0 ? "No meals logged" : `${count} ${count === 1 ? "meal" : "meals"} logged`);
const isSupportive = (f: Food): f is SupportiveFood => f.state === "supportive";

/** href: where the card leads, on a page that is not already there. log: the meal form for that day, on the Today screen. past: an earlier day, which has no "what is left". */
export function FoodCard({ food, href, log, past = false }: { food: Food; href?: string; log?: string; past?: boolean }) {
  const title = past ? "Food that day" : "Food today";
  const look = log ? `${css.card} ${css.titled}` : css.card;
  const head = log ? <div className={css.head}><h2>{title}</h2><Link className={css.button} href={log}>Log a meal</Link></div> : <h2>{title}</h2>;
  const open = href && <Link className={css.open} href={href}>Open food</Link>;
  // First, and on its own: in supportive mode nothing about figures is ever looked at.
  if (isSupportive(food)) {
    return (
      <section className={look} aria-label={title}>
        {head}
        <p className={css.main}>{meals(food.meals_logged)}</p>
        {open}
      </section>
    );
  }
  if (!["logged", "empty"].includes(food.state) || !(past ? ["not_today"] : TARGET_STATES).includes(food.target_state)) return <UpdateNeeded title={title} />;
  return <Counted title={title} food={food} look={look} head={head} open={open} />;
}

function Counted({ title, food, look, head, open }: { title: string; food: CountedFood; look: string; head: ReactNode; open: ReactNode }) {
  const { estimated: est, uncounted_count: missed, remaining } = food;
  const left = remaining && NUTRIENTS.flatMap((k) => (remaining[k] ? [{ k, ...remaining[k] }] : []));
  return (
    <section className={look} aria-label={title}>
      {head}
      <p className={est ? `${css.main} ${css.total}` : css.main}>{est ? about(est.kcal, "kcal") : meals(food.meals_logged)}</p>
      {est && (
        <>
          <p className={css.line}>
            {meals(food.meals_logged)}. {est.partial ? "Estimate for the foods we can count." : "Estimate."}
          </p>
          <p className={css.line}>
            Protein {about(est.protein_g, "g")}, carbs {about(est.carbs_g, "g")}, fat {about(est.fat_g, "g")}
          </p>
        </>
      )}
      {missed > 0 && <p className={css.line}>{missed === 1 ? "1 entry isn't counted." : `${missed} entries aren't counted.`}</p>}
      {left && left.length > 0 && (
        <ul className={css.list} aria-label="Left of today's coach target">
          {left.map(({ k, text, target }, i) => (
            <li key={k} className={css.row}>
              <span>{text}{k === "kcal" && ` (coach target ${n(target)} kcal)`}</span>
              {i === 0 && <CoachTag />}
            </li>
          ))}
        </ul>
      )}
      {food.target_state === "not_started" && <p className={css.note}>No food target started yet.</p>}
      {food.notes.map((note) => (
        <p key={note} className={css.note}>{note}</p>
      ))}
      {open}
    </section>
  );
}
