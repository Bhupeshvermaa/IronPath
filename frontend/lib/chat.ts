// One message to the coach: kept on this device until its reply is here, and the reply read as it comes.
import { ApiError, openReply, sendMessage, UnreadableAnswer } from "./api";
import { heardOfPause } from "./copy";
import { CHAT_KEY, readSession } from "./session";
import type { Card, Reply } from "./types";

/** key: the server answers one key once, so the same message sent again under it never records a fact twice. */
export type Message = { text: string; key: string };

const RETRIES = 5;
const SILENT_MS = 20_000; // the server sends a sign of life every 5 seconds

export function waitingMessage(): Message | null {
  try {
    const m = readSession() && JSON.parse(localStorage.getItem(CHAT_KEY) ?? "null");
    return typeof m?.text === "string" && m.text && typeof m.key === "string" && m.key ? { text: m.text, key: m.key } : null;
  } catch {
    return null;
  }
}
/** A device that can't keep it still sends it: it may be about chest pain. */
export function keepMessage(m: Message): void {
  try {
    localStorage.setItem(CHAT_KEY, JSON.stringify(m));
  } catch {
    // then only this page knows its key
  }
}
/** Only this one: another tab may be waiting for its own. */
export function dropMessage(key: string): void {
  if (waitingMessage()?.key !== key) return;
  try {
    localStorage.removeItem(CHAT_KEY);
  } catch {
    // blocked storage holds none
  }
}

/** The server ended the turn without a reply. words: its own, for the user. */
export class NoReply extends Error {
  constructor(readonly words: string) {
    super("no reply");
  }
}

const text = (x: unknown): x is string => typeof x === "string" && x !== "";
export const isCard = (c: Partial<Card> | null): c is Card => text(c?.confirm_id) && text(c.kind) && (c.summary === null || typeof c.summary === "string");
const isExtra = (x: { text?: unknown } | null | undefined) => x === undefined || x === null || text(x.text);
function isReply(x: unknown): x is Reply {
  const r = x as Partial<Reply> | null;
  return text(r?.message_markdown) && text(r.safety_level) && Array.isArray(r.confirmations) && r.confirmations.every(isCard)
    && Array.isArray(r.receipts) && r.receipts.every((f) => typeof f?.summary === "string")
    && (r.question === null || r.question === undefined || typeof r.question === "string") && isExtra(r.support) && isExtra(r.relief);
}

type Step = { name: string; data: string };
/** The whole steps in what has arrived, and what is left over: a chunk may hold half a step, or several. */
export function steps(buffer: string): { found: Step[]; rest: string } {
  const parts = buffer.split("\n\n");
  const rest = parts.pop()!;
  const found = parts.map((p) => {
    const lines = p.split("\n");
    const of = (start: string) => lines.filter((l) => l.startsWith(start)).map((l) => l.slice(start.length)).join("\n");
    return { name: of("event: "), data: of("data: ") };
  }).filter((s) => s.name); // ": keepalive" has none
  return { found, rest };
}

const parsed = (data: string): unknown => {
  try {
    return JSON.parse(data);
  } catch {
    return null;
  }
};

/** One connection. Null when it was cut off or went silent before the end. */
async function listen(token: string, event: string, onStep: (name: string) => void, signal: AbortSignal): Promise<Reply | null> {
  const line = new AbortController();
  const stop = () => line.abort();
  signal.addEventListener("abort", stop);
  let timer = setTimeout(stop, SILENT_MS);
  try {
    const body = await openReply(token, event, line.signal);
    const reader = body.getReader();
    const decoder = new TextDecoder();
    line.signal.addEventListener("abort", () => void reader.cancel().catch(() => {}));
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done || line.signal.aborted) return null;
      clearTimeout(timer);
      timer = setTimeout(stop, SILENT_MS);
      const { found, rest } = steps(buffer + decoder.decode(value, { stream: true }));
      buffer = rest;
      for (const { name, data } of found) {
        const got = name === "done" || name === "error" ? parsed(data) : null;
        if (name === "error") throw new NoReply(String((got as { message?: unknown } | null)?.message ?? ""));
        if (name === "done") {
          if ((got as Partial<Reply> | null)?.safety_level === "red") heardOfPause(); // first: also when the rest can't be read
          if (!isReply(got)) throw new UnreadableAnswer();
          return got;
        }
        onStep(name);
      }
    }
  } catch (e) {
    if (e instanceof NoReply || e instanceof UnreadableAnswer || (e instanceof ApiError && e.status !== 0 && e.status < 500)) throw e;
    return null;
  } finally {
    clearTimeout(timer);
    signal.removeEventListener("abort", stop);
  }
}

/** Sends the message and waits for its reply. A cut connection is opened again: the server then tells every step from the start.
 *  Throws ApiError, NoReply or UnreadableAnswer; ApiError 0 is no answer, and also a page that was left (signal). */
export async function converse(token: string, m: Message, onStep: (name: string) => void, signal: AbortSignal): Promise<Reply> {
  const event = await sendMessage(token, m);
  for (let i = 0; !signal.aborted; i++) {
    const reply = await listen(token, event, onStep, signal);
    if (reply) return reply;
    if (i >= RETRIES) break;
    await new Promise((r) => setTimeout(r, 500 * 2 ** i));
  }
  throw new ApiError(0);
}
