import type { Safety } from "../lib/types";
import css from "./card.module.css";
import { DoctorLink } from "./DoctorLink";

// Codes come as "S1_CHEST_PAIN,S1_FAINTING" or "NOTE,S1_FAINTING". The part before the first "_" is where it was told.
const REASONS: Record<string, string> = {
  CHEST_PAIN: "Chest pain",
  HEAD_PAIN: "Pain in your head",
  SEVERE_HEADACHE: "A severe headache",
  SEVERE_PAIN: "Severe pain",
  FAINTING: "Fainting or feeling faint",
  BREATHING: "Trouble breathing",
  NUMBNESS: "Numbness",
  WEAKNESS: "Sudden weakness",
  DARK_URINE: "Dark urine",
};
const SOURCES = ["NOTE", "MEAL"];
const OTHER = "A symptom you told us about";

/** Each reason once, in plain words. A code nobody has worded yet still counts, but is never shown. */
export function holdReasons(safety: Safety): string[] {
  const said = safety.holds.flatMap(({ value }) => {
    const codes = (value.reason_code ?? "").split(",").map((c) => c.trim()).filter((c) => c && !SOURCES.includes(c));
    return codes.length ? codes.map((c) => REASONS[c.replace(/^[A-Z0-9]+_/, "")] ?? OTHER) : [OTHER];
  });
  const once = [...new Set(said)];
  return once.length > 1 ? once.filter((r) => r !== OTHER) : once;
}

/** here: on the coach's own page, which needs no link to itself. */
export function SafetyBanner({ safety, here = false }: { safety: Safety; here?: boolean }) {
  const number = safety.emergency_number;
  return (
    <section className={`${css.card} ${css.safety}`} role="alert" aria-label="Safety">
      <h2>Training and cardio are paused</h2>
      <p>You told us about:</p>
      <ul>
        {holdReasons(safety).map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>
      <p className={css.line}>
        Please get it checked by a doctor before you exercise again. If you have symptoms now or they get worse, get urgent medical
        help.
      </p>
      <a className={css.call} href={`tel:${number}`}>
        Call {number}
      </a>
      {!here && <div><DoctorLink /></div>}
    </section>
  );
}
