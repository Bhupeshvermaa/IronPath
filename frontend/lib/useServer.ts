"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, logout, UnreadableAnswer } from "./api";
import { clearSession, leaveNotice, onSessionChange, readSession } from "./session";

const NO_ANSWER = "We couldn't reach Iron Path. Check your connection and try again.";
const UNREADABLE = "This version of the app can't read the answer. Reload the page to get the newest one.";

const SLOW_MS = 4000; // decided 25 Dec 2026: no answer by then, and what this device kept is shown meanwhile

/** What a signed-in page shows from the server: loaded at once, again on coming back to the tab (unless once: a form keeps
 *  what is being written), and gone when a load fails or the sign-in ends. saved: the copy this
 *  device keeps. With it, no answer leaves what was read last on screen, or shows the copy (after SLOW_MS also while still waiting);
 *  unchecked then says when that was read, else it is null.
 *  read and saved must stay the same functions. */
export function useServer<T>(read: (token: string) => Promise<T>, { once = false, saved }: { once?: boolean; saved?: () => { data: T; at: Date } | null } = {}) {
  const keep = saved !== undefined;
  const router = useRouter();
  const [data, setData] = useState<T | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [checked, setChecked] = useState<Date | null>(null);
  const [waiting, setWaiting] = useState(false); // the copy is on screen, and the answer may still come
  const [leaving, setLeaving] = useState(false);
  const shown = useRef(false); // something is on screen
  shown.current = data !== null;
  const latest = useRef(0); // only the newest load may change the page

  /** True when e says the sign-in ended: then the user is on the way to sign in again. */
  const ended = useCallback((e: unknown, token: string) => {
    if (!(e instanceof ApiError) || e.status !== 401) return false;
    clearSession(token);
    leaveNotice("You've been signed out. Please sign in again.");
    router.replace("/signin");
    return true;
  }, [router]);

  const load = useCallback(async () => {
    const mine = ++latest.current;
    const session = readSession();
    if (!session) {
      setData(null);
      router.replace("/signin");
      return;
    }
    const showCopy = () => {
      const copy = shown.current ? null : saved?.();
      if (!copy) return false;
      setData(copy.data);
      setChecked(copy.at);
      return true;
    };
    const slow = setTimeout(() => {
      if (mine === latest.current && showCopy()) setWaiting(true);
    }, SLOW_MS);
    try {
      const got = await read(session.token);
      if (mine !== latest.current) return;
      setData(got);
      setChecked(new Date());
      setProblem(null);
    } catch (e) {
      if (mine !== latest.current) return;
      const silent = e instanceof ApiError && (e.status === 0 || e.status >= 500);
      if (!saved || !silent) setData(null); // old figures are never left on screen as if they were today's
      else showCopy();
      if (!ended(e, session.token)) setProblem(e instanceof UnreadableAnswer ? UNREADABLE : NO_ANSWER);
    } finally {
      clearTimeout(slow);
      if (mine === latest.current) setWaiting(false);
    }
  }, [read, router, ended, saved]);

  const newest = useRef(load); // a delete begun on one day and answered on another loads the day now on screen
  useEffect(() => {
    newest.current = load;
    setData(null); // another read, such as another day: the last one's figures go first
    setProblem(null);
    void load();
    const seen = () => {
      if (!once && document.visibilityState === "visible") void load();
    };
    document.addEventListener("visibilitychange", seen); // coming back later, or on another day
    if (keep) window.addEventListener("online", seen);
    const stop = onSessionChange(() => {
      setData(null); // another tab signed out, or someone else in
      void load();
    });
    return () => {
      latest.current++;
      document.removeEventListener("visibilitychange", seen);
      window.removeEventListener("online", seen);
      stop();
    };
  }, [load, once, keep]);

  async function signOut() {
    setLeaving(true);
    latest.current++;
    const token = readSession()?.token;
    try {
      if (token) await logout(token);
    } catch {
      leaveNotice("You're signed out on this device, but we couldn't reach the server to end the sign-in there.");
    }
    clearSession();
    setData(null);
    router.replace("/signin");
  }

  const retry = () => {
    setProblem(null);
    void load();
  };
  /** Takes the page's content away at once, such as figures that may no longer be shown. A load must follow. */
  const clear = () => {
    latest.current++;
    setData(null);
    setProblem(null);
  };
  const unchecked = problem !== null || waiting ? checked : null;
  return { data, problem, unchecked, waiting, clear, load: () => newest.current(), retry, ended, signOut, leaving };
}
