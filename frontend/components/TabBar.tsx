import Link from "next/link";
import css from "./TabBar.module.css";

/** The pages with the bar. Train opens a training page, which has none (canvas, 23 Dec 2026). */
export type Tab = "/" | "/food" | "/coach";
const line = { "aria-hidden": true, width: 24, height: 24, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round" } as const;

/** The bar at the foot of the everyday pages. Only pages that exist: Progress gets its place, and Train the middle, when it is built. */
export function TabBar({ here }: { here: Tab }) {
  const tab = (href: Tab, name: string, d: string) => (
    <Link className={css.tab} href={href} aria-current={here === href ? "page" : undefined}><svg {...line}><path d={d} /></svg>{name}</Link>
  );
  return (
    <nav className={css.bar} aria-label="Main">
      <div>
        {tab("/", "Today", "M4 11l8-7 8 7v9H4z")}
        {tab("/food", "Food", "M3 11h18a9 9 0 0 1-18 0zM9 7c0-2 2-2 2-4M14 7c0-2 2-2 2-4")}
        <Link className={css.train} href="/workout" aria-label="Train">
          <svg aria-hidden="true" width="34" height="34" viewBox="0 0 34 34" fill="currentColor"><rect x="1" y="15" width="32" height="4" rx="2" /><rect x="5" y="9" width="5" height="16" rx="2" /><rect x="24" y="9" width="5" height="16" rx="2" /></svg>
        </Link>
        {tab("/coach", "Coach", "M4 4h16v12h-9l-5 4v-4H4z")}
      </div>
    </nav>
  );
}
