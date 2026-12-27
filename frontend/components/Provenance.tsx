import type { ReactNode } from "react";
import css from "./Provenance.module.css";

// How a value says where it comes from (docs/ui-spec-canvas-2026-12-23.md, section 3). It only marks what the server already said, and works nothing out.

/** FACT: the user logged it. */
export const Fact = ({ children }: { children: ReactNode }) => <span className={css.fact}>{children}</span>;
/** REC: beside a target or suggestion of the coach. */
export const CoachTag = () => <span className={css.coach}>Coach</span>;
/** EST: the "≈" stays inside the underline. */
export const Estimate = ({ children }: { children: ReactNode }) => <span className={css.estimate}>{children}</span>;
/** An amount the app filled in and the user has not changed. */
export const Assumed = ({ children }: { children: ReactNode }) => <span className={css.assumed}>{children}</span>;
