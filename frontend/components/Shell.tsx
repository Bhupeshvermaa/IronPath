import Link from "next/link";
import type { ReactNode } from "react";
import css from "./Shell.module.css";

const longDay = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-IN", { timeZone: "UTC", weekday: "long", day: "numeric", month: "long" });

type Page = { problem: string | null; retry: () => void; signOut: () => void; leaving: boolean };

/** The frame of a signed-in page: title, sign out, the Today and Food switch, then the page, a problem or "loading". */
export function Shell({ title, day, here, page, children }: {
  title: string; day?: string; here: "/" | "/food"; page: Page; children: ReactNode;
}) {
  return (
    <main>
      <header className={css.head}>
        <div>
          <h1>{title}</h1>
          {day && <p>{longDay(day)}</p>}
        </div>
        <button className="quiet" onClick={page.signOut} disabled={page.leaving}>Sign out</button>
      </header>
      <nav className={css.nav} aria-label="Pages">
        <Link href="/" aria-current={here === "/" ? "page" : undefined}>Today</Link>
        <Link href="/food" aria-current={here === "/food" ? "page" : undefined}>Food</Link>
      </nav>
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
