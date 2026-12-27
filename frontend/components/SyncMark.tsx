import { MARK, type Mark } from "../lib/sets";
import css from "./Training.module.css";
import { Bang } from "./Wrong";

const Icon = ({ d }: { d: string }) => (
  <svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={d} /></svg>
);

/** Where a change is: at the server, only on this device, or refused. In words, with a sign of its own, and never by colour alone. */
export const SyncMark = ({ mark }: { mark: Mark }) => (
  <p className={`${css.mark} ${css[mark]}`}>
    {mark === "attention" ? <Bang /> : <Icon d={mark === "synced" ? "M3 9.5l4 4 8-9" : "M2 2l14 14M2 7c2-2 4-3 7-3M5 10c1-1 2-1.5 4-1.5M9 14h0"} />}{MARK[mark]}
  </p>
);
