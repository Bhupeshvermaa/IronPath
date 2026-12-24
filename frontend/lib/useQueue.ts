"use client";

import { useEffect, useMemo, useRef, useSyncExternalStore } from "react";
import { countUnsent, forget, messages, noAnswer, parse, stored, subscribe, stopSync, sync, type Queue, type Said, type Stop } from "./queue";

/** This user's changes on this device, kept up to date while they are sent. */
export function useQueue(user: string): Queue {
  const text = useSyncExternalStore(subscribe, () => stored(user), () => "");
  return useMemo(() => parse(text), [text]);
}

/** This user's changes that a page's own copy from the server lacks. sent: the ones it had when the page read it. mine: the ones this page shows.
 *  It forgets only those, so nothing goes from another tab that has not loaded them. Once no more can be sent, the page is loaded again. */
export function usePageQueue(user: string, sent: string[], load: () => Promise<void>, mine: (sid: string) => boolean): Queue {
  const all = useQueue(user);
  const queue: Queue = { ...all, ops: all.ops.filter((o) => !sent.includes(o.id)) };
  const own = all.ops.filter((o) => mine(o.sid) && sent.includes(o.id)).map((o) => o.id).join();
  useEffect(() => {
    if (own) forget(user, own.split(","));
  }, [user, own]);
  const head = queue.ops.find((o) => o.state !== "sent");
  const news = !head || head.state === "refused" ? queue.ops.filter((o) => o.state === "sent" || o === head).map((o) => o.id + o.state).join() : "";
  const reload = useRef(load);
  reload.current = load;
  useEffect(() => {
    if (news) void reload.current();
  }, [news]);
  return queue;
}

/** The words of a pain on this device that stops the workout and that the server doesn't know of yet, else null. */
export function useStop(): Stop | null {
  const text = useSyncExternalStore(subscribe, () => JSON.stringify(countUnsent().stop), () => "null");
  return useMemo(() => JSON.parse(text), [text]);
}

/** What the server said to the signed-in user's notes, until it is dismissed. */
export function useMessages(): { user: string; said: Said[] } {
  const text = useSyncExternalStore(subscribe, () => JSON.stringify(messages()), () => '{"user":"","said":[]}');
  return useMemo(() => JSON.parse(text), [text]);
}

/** For a page that shows a pause or food figures: once the server knows of a stop, or a note paused training or switched figures off,
 *  what is on screen goes at once and the page is loaded again. */
export function useNews(page: { load: () => Promise<void>; clear: () => void }): void {
  const stop = useStop() !== null;
  const said = useMessages().said.map((m) => m.id).join();
  const had = useRef({ stop, said });
  useEffect(() => {
    const before = had.current;
    had.current = { stop, said };
    const news = said.split(",").some((id) => id && !before.said.split(",").includes(id));
    if (news) page.clear();
    if (news || (before.stop && !stop)) void page.load();
  }); // page is new each time
}

/** Sends what is waiting while a signed-in page is open: at once, when the signal is back, and on coming back to the tab. */
export function useSync(ended: (e: unknown, token: string) => boolean): { n: number; refused: boolean; stop: Stop | null; silent: boolean } {
  useEffect(() => {
    const go = () => void sync(ended);
    const seen = () => document.visibilityState === "visible" && go();
    go();
    window.addEventListener("online", go);
    document.addEventListener("visibilitychange", seen);
    return () => {
      window.removeEventListener("online", go);
      document.removeEventListener("visibilitychange", seen);
      stopSync();
    };
  }, [ended]);
  const text = useSyncExternalStore(subscribe, () => JSON.stringify({ ...countUnsent(), silent: noAnswer() }), () => '{"n":0,"refused":false,"stop":null,"silent":false}');
  return JSON.parse(text);
}
