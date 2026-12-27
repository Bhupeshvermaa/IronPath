"use client";

import Link from "next/link";
import { type ReactNode, useState } from "react";
import { longDay } from "../lib/day";
import { sync } from "../lib/queue";
import { useSync } from "../lib/useQueue";
import { Back } from "./Back";
import css from "./Shell.module.css";
import { Messages } from "./Messages";
import { StopBox } from "./StopBox";
import { type Tab, TabBar } from "./TabBar";

type Page = { problem: string | null; retry: () => void; signOut: () => void; leaving: boolean; ended: (e: unknown, token: string) => boolean };
const changes = (n: number) => (n === 1 ? "1 workout change is" : `${n} workout changes are`);

/** The frame of a signed-in page: title (on Today the date itself), action (the page's main link), sign out on Today, the tab bar on Today, Food and Coach, back (a page opened from another one: the way back, and no bar), top (it stays while the page loads), then the page, a problem or "loading".
 *  It also sends the workout changes waiting on this device, and says when they can't be sent. */
export function Shell({ title, day, back, when, here, page, action, top, children }: {
  title: string; day?: string; when?: string; page: Page; action?: ReactNode; top?: ReactNode; children: ReactNode;
} & ({ here: Tab; back?: undefined } | { here: string; back: string })) {
  const { n, refused, stop, silent } = useSync(page.ended);
  const [asking, setAsking] = useState(false);
  return (
    <>
    <main className={back === undefined ? css.tabs : undefined}>
      {back !== undefined ? <Back href={back} title={title} when={when} /> : <header className={here === "/" ? `${css.head} ${css.today}` : here === "/coach" ? `${css.head} ${css.small}` : css.head}>
        {here === "/" ? <><span className={css.tile} aria-hidden="true">IP</span><h1>{day ? longDay(day) : title}</h1></> : (
          <div>
            <h1>{title}</h1>
            {day && <p>{longDay(day)}</p>}
          </div>
        )}
        {action}
        {here === "/" && <button className="quiet" onClick={() => (n ? setAsking(true) : page.signOut())} disabled={page.leaving || asking}>Sign out</button>}
      </header>}
      {asking && (
        <div className={css.waiting} role="group" aria-label="Sign out with changes waiting?">
          <p>{changes(n)} not sent yet. {n === 1 ? "It stays" : "They stay"} on this device, and {n === 1 ? "is" : "are"} sent after you sign in here again.</p>
          <div>
            <button key="stay" className="quiet" onClick={() => setAsking(false)}>Stay signed in</button>
            <button key="go" onClick={page.signOut} disabled={page.leaving}>Sign out anyway</button>
          </div>
        </div>
      )}
      {stop && <div className={css.stop}><StopBox stop={stop} /></div>}
      <div className={css.messages}><Messages /></div>
      {n > 0 && (refused || silent) && (
        <div className={css.waiting} role="status">
          <p>{changes(n)} saved on this device, not sent yet.</p>
          {refused ? !here.startsWith("/workout") && <Link href="/workout">See what needs attention</Link>
            : <button className="quiet" onClick={() => void sync()}>Try now</button>}
        </div>
      )}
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
    {back === undefined && <TabBar here={here} />}
    </>
  );
}
