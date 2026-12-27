"use client";

import css from "../app/signin/page.module.css";

const INDIA = "Asia/Kolkata";
export type NewAccount = { invite: string; birth: string; tz: string; consent: boolean };
export const EMPTY_ACCOUNT: NewAccount = { invite: "", birth: "", tz: INDIA, consent: false };

/** This device's timezone when it isn't India's, which browsers also call Asia/Calcutta; else null. */
function elsewhere(): string | null {
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return !tz || tz === INDIA || tz === "Asia/Calcutta" ? null : tz;
}

/** What a new account needs besides the email. The server checks all of it. code: null while the one from the sign-in step still holds. */
export function SignUpForm({ email, form, set, code, setCode, error, busy, submit }: {
  email: string; form: NewAccount; set: (form: NewAccount) => void; code: string | null; setCode: (code: string) => void;
  error: string | null; busy: boolean; submit: () => void;
}) {
  const other = elsewhere();
  return (
    <form className={css.form} aria-label="Create your account" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <p>Your account will use {email}.</p>
      <label htmlFor="invite">Invite code</label>
      <input id="invite" required minLength={8} maxLength={40} autoComplete="off" autoCapitalize="characters" spellCheck={false} placeholder="XXXX-XXXX-XXXX"
        value={form.invite} onChange={(e) => set({ ...form, invite: e.target.value })} />
      <label htmlFor="birth">Birth date</label>
      <input id="birth" type="date" required autoComplete="bday" value={form.birth} onChange={(e) => set({ ...form, birth: e.target.value })} />
      {other === null ? <p>Your days follow India time.</p> : (
        <fieldset className={css.choice}>
          <legend>Which time do your days follow?</legend>
          <label><input type="radio" name="tz" checked={form.tz === INDIA} onChange={() => set({ ...form, tz: INDIA })} />India time</label>
          <label><input type="radio" name="tz" checked={form.tz === other} onChange={() => set({ ...form, tz: other })} />This device&apos;s time ({other.replaceAll("_", " ")})</label>
          <p>This can&apos;t be changed in the app yet.</p>
        </fieldset>
      )}
      {/* For testing with made-up people only: real testers need a reviewed privacy notice first (decided 25 Dec 2026). */}
      <label className={css.consent}>
        <input type="checkbox" required checked={form.consent} onChange={(e) => set({ ...form, consent: e.target.checked })} />
        <span>I agree that Iron Path stores and uses the health information I give it, such as my weight, sleep, pain and food, to coach me.</span>
      </label>
      {code !== null && (
        <>
          <label htmlFor="code">6-digit code</label>
          <input id="code" className={css.code} inputMode="numeric" autoComplete="one-time-code" required pattern="\s*[0-9]{6}\s*" title="6 digits"
            value={code} onChange={(e) => setCode(e.target.value)} />
        </>
      )}
      {error && <p className={css.error} role="alert">{error}</p>}
      <button type="submit" disabled={busy}>Create account</button>
    </form>
  );
}
