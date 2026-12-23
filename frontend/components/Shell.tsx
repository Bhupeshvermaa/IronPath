import Link from "next/link";
import type { ReactNode } from "react";
import { longDay } from "../lib/day";
import css from "./Shell.module.css";

type Page = { problem: string | null; retry: () => void; signOut: () => void; leaving: boolean };

/** The frame of a signed-in page: title, sign out, the Today and Food switch, top (it stays while the page loads), then the page, a problem or "loading". */
export function Shell({ title, day, lead = "", here, page, top, children }: {
  title: string; day?: string; lead?: string; here: "/" | "/food"; page: Page; top?: ReactNode; children: ReactNode;
}) {
  return (
    <main>
      <header className={css.head}>
        <div>
          <h1>{title}</h1>
          {day && <p>{lead}{longDay(day)}</p>}
        </div>
        <button className="quiet" onClick={page.signOut} disabled={page.leaving}>Sign out</button>
      </header>
      <nav className={css.nav} aria-label="Pages">
        <Link href="/" aria-current={here === "/" ? "page" : undefined}>Today</Link>
        <Link href="/food" aria-current={here === "/food" ? "page" : undefined}>Food</Link>
      </nav>
      {top}
      {children || (page.problem ? (
        <div className={css.problem} role="alert">
          <p>{page.problem}</p>
          <button onClick={page.retry}>Try again</button>
        </div>
      ) : (
        <p role="status">Loading…</p>
      ))}
    </main>
  );
}
