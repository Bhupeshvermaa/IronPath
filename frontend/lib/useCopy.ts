"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError, copyMeal } from "./api";
import { localAt, longDay } from "./day";
import { copyRequest, slotWord } from "./meal";
import { onSessionChange, readSession } from "./session";
import type { CopiedMeal, CopyRequest } from "./types";

/** What went wrong, in plain words. told: the user's own words for a meal that has no list of foods. */
export type Refused = { text: string; told: string[] };

function refusal({ code, copiedFrom, texts }: ApiError, slot: string): Refused {
  const meal = slotWord(slot);
  const on = copiedFrom ? ` on ${longDay(copiedFrom)}` : "";
  const said: Record<string, string> = {
    nothing_to_copy: `There's no earlier ${meal} to copy yet.`,
    only_told_in_chat: `Your last ${meal}${on} was told to the coach in chat, so it has no list of foods to copy. Log it here once and you can copy it next time.`,
    too_many_foods: `Your last ${meal}${on} has too many foods to copy as one meal.`,
    id_conflict: `This ${meal} couldn't be copied. Check whether it's already in your list.`,
    bad_time: "This couldn't be copied, because the time looks wrong. Check your device's clock.",
    notes_unavailable: "This can't be copied right now. Please try again later.",
  };
  return { text: said[code] ?? `This ${meal} couldn't be copied.`, told: code === "only_told_in_chat" ? texts : [] };
}

type Page = { load: () => Promise<void>; clear: () => void; ended: (e: unknown, token: string) => boolean };

/** Copying a meal. It lives in the page, not in the day on screen, so a lock or a safety message outlasts a reload or another day. */
export function useCopy(page: Page) {
  const [open, setOpen] = useState(false);
  const [slot, setSlot] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<Refused | null>(null);
  const [unsure, setUnsure] = useState<CopyRequest | null>(null); // sent with no answer: only this same request may go again
  const [done, setDone] = useState<CopiedMeal | null>(null);
  const [tz, setTz] = useState("UTC"); // the profile's, kept from the tap: the message outlasts the day's data
  const sending = useRef(false);
  const user = useRef(0); // whose copy this is: another sign-in in this browser never sees or resends it

  function reset() {
    setOpen(false);
    setSlot("");
    setBusy(false);
    setRefused(null);
    setUnsure(null);
    setDone(null);
    sending.current = false;
  }
  useEffect(() => {
    const stop = onSessionChange(() => {
      user.current++;
      reset();
    });
    return () => {
      user.current++;
      stop();
    };
  }, []);

  async function send(request: CopyRequest) {
    if (sending.current) return;
    const mine = user.current;
    const token = readSession()?.token ?? "";
    sending.current = true;
    setBusy(true);
    setRefused(null);
    try {
      const copied = await copyMeal(token, request);
      if (mine !== user.current) return;
      if (copied.note_effect && copied.note_effect.level !== "none") page.clear(); // no figure stays up while the day loads again
      reset();
      setDone(copied);
      void page.load();
    } catch (e) {
      if (mine !== user.current) return;
      sending.current = false;
      setBusy(false);
      if (page.ended(e, token)) return;
      const error = e instanceof ApiError ? e : new ApiError(0);
      if (error.status === 0 || (error.status >= 500 && !error.code)) return setUnsure(request);
      setUnsure(null);
      setOpen(true);
      setRefused(refusal(error, request.meal_slot));
    }
  }

  /** today: the day on screen. When it is over, nothing is sent: the copy would land on a day the user isn't looking at. */
  function start(today: string, zone: string) {
    if (sending.current) return;
    if (!slot) return setRefused({ text: "Choose which meal to copy.", told: [] });
    const now = new Date();
    if (localAt(now, zone).day !== today) {
      setSlot("");
      setRefused({ text: "Your device shows a different day now, so nothing was copied. Check the day above and choose again.", told: [] });
      return void page.load();
    }
    setTz(zone);
    void send(copyRequest(slot, now));
  }

  return {
    open, slot, busy, refused, unsure, done, tz, start,
    show: () => setOpen(true),
    hide: () => { setOpen(false); setSlot(""); setRefused(null); },
    choose: (s: string) => { setSlot(s); setRefused(null); },
    again: () => { if (unsure) void send(unsure); },
    dismiss: () => setDone(null),
  };
}
export type Copy = ReturnType<typeof useCopy>;
