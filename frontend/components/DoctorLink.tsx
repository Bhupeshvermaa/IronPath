import Link from "next/link";
import css from "./card.module.css";

/** Pauses that end once the user confirms, in chat, that a doctor has checked them. */
export const DOCTOR_ENDS = ["on_hold", "clearance_pending"];

/** The way out of a pause: only the coach can offer the card that lifts it. */
export function DoctorLink() {
  return <Link className={css.open} href="/coach">Has a doctor checked you? Tell the coach.</Link>;
}
