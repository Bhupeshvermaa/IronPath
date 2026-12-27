import type { ReactNode } from "react";
import css from "./Info.module.css";

/** A quiet note of the server, as it is worded there. */
export const Info = ({ children }: { children: ReactNode }) => (
  <p className={css.info}>
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
      <circle cx="8" cy="8" r="6.5" /><path d="M8 7v4M8 4.6v.2" />
    </svg>
    <span>{children}</span>
  </p>
);
