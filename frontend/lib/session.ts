// The sign-in kept on this device. Decided 23 Dec 2026: localStorage, so reopening the app needs no new code. Any script
// on the page could read it, so the app loads no third-party scripts. Review before real testers join.
const KEY = "ironpath.session";
/** Today's workout, saved for this sign-in only (lib/copy.ts). */
export const COPY_KEY = "ironpath.workout";
/** A message to the coach that has no reply yet, for this sign-in only (lib/chat.ts). */
export const CHAT_KEY = "ironpath.chat";
export type Session = { token: string; expires_at: string };

export function readSession(): Session | null {
  try {
    const s = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (typeof s?.token === "string" && s.token && Date.parse(s.expires_at) > Date.now()) return s;
    end();
  } catch {
    // unreadable or blocked storage: signed out
  }
  return null;
}

function end(): void {
  localStorage.removeItem(CHAT_KEY);
  localStorage.removeItem(COPY_KEY);
  localStorage.removeItem(KEY);
}

/** False when the browser refuses to store it (private mode, blocked site data). */
export function saveSession({ token, expires_at }: Session): boolean {
  try {
    localStorage.removeItem(COPY_KEY); // both may be someone else's
    localStorage.removeItem(CHAT_KEY);
    localStorage.setItem(KEY, JSON.stringify({ token, expires_at }));
    return true;
  } catch {
    return false;
  }
}

/** Ends the sign-in on this device. Given a token, only that one: a late 401 must not end a newer sign-in. */
export function clearSession(token?: string): void {
  if (token && readSession()?.token !== token) return;
  try {
    end();
  } catch {
    // nothing is stored then
  }
}

/** Calls back when another tab signs in or out. */
export function onSessionChange(run: () => void): () => void {
  const heard = (e: StorageEvent) => {
    if (e.key === KEY || e.key === null) run();
  };
  window.addEventListener("storage", heard);
  return () => window.removeEventListener("storage", heard);
}

// One line for the sign-in page to show once, such as why the user is there.
let notice: string | null = null;
export const leaveNotice = (text: string) => void (notice = text);
export function takeNotice(): string | null {
  const text = notice;
  notice = null;
  return text;
}
