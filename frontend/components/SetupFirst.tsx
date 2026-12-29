import Link from "next/link";
import type { ReactNode } from "react";
import css from "./card.module.css";

/** Stands where a page would be until all steps of setting up are answered. Only the server says so. children: another way on, under the first. */
export function SetupFirst({ name, children }: { name: string; children?: ReactNode }) {
  return (
    <section className={`${css.card} ${css.titled} ${css.plain}`} aria-label="Finish setting up first">
      <h2>Finish setting up first</h2>
      <p>{name} opens once all five steps are answered.</p>
      <Link className={css.button} href="/setup">Set up your plan</Link>
      {children}
    </section>
  );
}
