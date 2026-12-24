"use client";

import { useEffect, useMemo, useSyncExternalStore } from "react";
import { countUnsent, noAnswer, parse, stored, subscribe, stopSync, sync, type Queue, type Stop } from "./queue";

/** This user's changes on this device, kept up to date while they are sent. */
export function useQueue(user: string): Queue {
  const text = useSyncExternalStore(subscribe, () => stored(user), () => "");
  return useMemo(() => parse(text), [text]);
}

/** The words of a pain on this device that stops the workout and that the server doesn't know of yet, else null. */
export function useStop(): Stop | null {
  const text = useSyncExternalStore(subscribe, () => JSON.stringify(countUnsent().stop), () => "null");
  return useMemo(() => JSON.parse(text), [text]);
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
