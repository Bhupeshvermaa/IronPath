import type { ReactNode } from "react";
import css from "./Wrong.module.css";

/** The "!" of a mistake or of something that needs the user. */
export const Bang = () => (
  <svg className={css.bang} aria-hidden="true" width="16" height="16" viewBox="0 0 16 16"><circle cx="8" cy="8" r="8" fill="currentColor" /><path d="M8 4v4.8M8 11.6v.2" strokeWidth="2" strokeLinecap="round" /></svg>
);

/** What went wrong, in bold words with a mark of its own. Never red: that is for pain and stop only. */
export const Wrong = ({ alert = false, children }: { alert?: boolean; children: ReactNode }) => (
  <p className={css.wrong} role={alert ? "alert" : undefined}><Bang /><span>{children}</span></p>
);
