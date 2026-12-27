import { TARGET_STATES, targetWords } from "../lib/meal";
import { type CountedDay, type Day, NUTRIENTS, type Range } from "../lib/types";
import css from "./Eaten.module.css";
import { Info } from "./Info";
import { CoachTag, Estimate } from "./Provenance";
import { RangeBar, whole } from "./RangeBar";
import { UpdateNeeded } from "./UpdateNeeded";

const NO_LEFT: Record<string, string> = {
  paused: "Your food targets are paused.", not_started: "No food target started yet.", not_today: "What's left of your target shows for today only.",
};

/** The day's total on the Food page (canvas, 23 Dec 2026). past: an earlier day, which has no "what is left". */
export function Eaten({ day, past }: { day: Day; past: boolean }) {
  // First, and on its own: in supportive mode nothing about figures is ever looked at.
  if (!("estimated" in day)) {
    return (
      <section className={css.eaten} aria-label={past ? "Food that day" : "Food today"}>
        <p className={css.first}>Regular meals and snacks matter most.</p>
        <p className={css.muted}>I&apos;m not showing any numbers for food right now.</p>
      </section>
    );
  }
  const title = past ? "Eaten that day" : "Eaten today";
  if (!(past ? ["not_today"] : TARGET_STATES).includes(day.target_state)) return <UpdateNeeded title={title} />;
  return <Counted title={title} day={day} />;
}

const Tile = ({ name, eaten }: { name: string; eaten: Range }) => (
  <li><p className={css.value}><Estimate>{`≈ ${whole(eaten.value)}`}</Estimate> g</p><p>{name}</p><p className={css.muted}>{whole(eaten.low)} to {whole(eaten.high)} g</p></li>
);

function Counted({ title, day }: { title: string; day: CountedDay }) {
  const { estimated: est, remaining } = day;
  const whose = targetWords(remaining?.set_by);
  const left = remaining ? NUTRIENTS.flatMap((k) => (remaining[k] ? [{ k, ...remaining[k] }] : [])) : [];
  return (
    <section className={css.eaten} aria-label={title}>
      <h2>{title}</h2>
      {est && (
        <>
          <p className={css.total}>
            <span><Estimate>{`≈ ${whole(est.kcal.value)}`}</Estimate> <small>kcal</small></span>
            {est.partial && <b>so far</b>}
          </p>
          {remaining?.kcal && <RangeBar kcal={est.kcal} target={remaining.kcal.target} partial={est.partial} />}
          <p className={css.muted}>Likely {whole(est.kcal.low)} to {whole(est.kcal.high)} kcal{est.partial && ", plus what isn't counted"}</p>
          <ul className={css.tiles} aria-label="Protein, carbs and fat eaten">
            <Tile name="protein" eaten={est.protein_g} /><Tile name="carbs" eaten={est.carbs_g} /><Tile name="fat" eaten={est.fat_g} />
          </ul>
        </>
      )}
      {left.length > 0 && (
        <ul className={css.left} aria-label={whose.left}>
          {left.map(({ k, text, target }, i) => (
            <li key={k}>
              {i === 0 ? <div className={css.first}><span>{text}</span>{whose.coach && <CoachTag />}</div> : text}
              {k === "kcal" && <p className={css.target}>{remaining?.set_by === "user" ? "Your own target" : "Today's target"}: {whole(target)} kcal</p>}
            </li>
          ))}
        </ul>
      )}
      {NO_LEFT[day.target_state] && <p className={css.none}>{NO_LEFT[day.target_state]}</p>}
      {day.notes.map((n) => <Info key={n}>{n}</Info>)}
    </section>
  );
}
