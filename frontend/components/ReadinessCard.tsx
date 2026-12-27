import Link from "next/link";
import type { ReactNode } from "react";
import { hours } from "../lib/body";
import type { Readiness } from "../lib/types";
import css from "./card.module.css";
import { UpdateNeeded } from "./UpdateNeeded";

const TITLE = "Readiness";
const REASON: Record<string, string> = {
  SLEEP_LT_6H: "You slept less than 6 hours.",
  FRAGMENTED_SLEEP_LT_7H: "Your sleep was broken, and under 7 hours.",
  LOW_ENERGY: "You told us your energy is low.",
  SORE_PLANNED_MUSCLE: "You told us you're very sore.",
  HIGH_STRESS_SHORT_SLEEP: "Your stress is high, and you slept less than 7 hours.",
};

/** What was told today, as facts. */
const facts = ({ sleep_hours, sleep_quality, sleep_fragmented, energy, stress, max_soreness }: Readiness["told"]) => [
  sleep_hours && `Slept ${hours(sleep_hours.value)}`,
  sleep_fragmented && (sleep_fragmented.value ? "Broken sleep" : "Unbroken sleep"),
  sleep_quality && `Sleep quality ${sleep_quality.value} of 5`,
  energy && `Energy ${energy.value} of 5`,
  stress && `Stress ${stress.value} of 5`,
  max_soreness && `Soreness ${max_soreness.value} of 10`,
].filter((x) => x !== null);

const EDIT = <Link className={css.open} href="/log" aria-label="Edit what you told us today">Edit</Link>;

/** On the page itself, with no card around it (canvas, 23 Dec 2026). */
function Row({ link, children }: { link: ReactNode; children: ReactNode }) {
  return <section className={css.bare} aria-label={TITLE}><div><h2>{TITLE}</h2>{children}</div>{link}</section>;
}

/** Never says that the user is fit to train, and never names a colour. With no verdict from the server it shows the facts alone. */
export function ReadinessCard({ readiness }: { readiness?: Readiness }) {
  const { state, told, estimate, lighter_session: lighter } = readiness ?? {};
  if (!told || !["check_in", "told_only", "ready"].includes(state!)) return <UpdateNeeded title={TITLE} />;
  if (state === "check_in") {
    return (
      <Row link={<Link className={css.open} href="/log">Log your sleep</Link>}>
        <p className={css.main}>Nothing logged for today yet</p>
      </Row>
    );
  }
  const said = facts(told);
  const list = <ul className={css.list} aria-label="What you told us today">{said.map((f) => <li key={f}>{f}</li>)}</ul>;
  if (state === "told_only") {
    return <Row link={EDIT}><p>What you told us today:</p>{list}</Row>;
  }
  const { level, reasons } = estimate?.value ?? {};
  const known = level === "green" ? reasons?.length === 0
    : level === "yellow" && reasons !== undefined && reasons.length > 0 && reasons.every((r) => Object.hasOwn(REASON, r));
  if (!known) return <UpdateNeeded title={TITLE} />;
  return (
    <Row link={EDIT}>
      <p className={css.main}>{level === "green" ? "Nothing you've told us suggests an easier day" : "You're not fully recovered today"}</p>
      {reasons!.map((r) => <p key={r} className={css.line}>{REASON[r]}</p>)}
      {level === "yellow" && lighter && (
        <p className={css.line}>Your targets today have fewer sets, and you stop each set with at least 3 reps left.</p>
      )}
      {list}
    </Row>
  );
}
