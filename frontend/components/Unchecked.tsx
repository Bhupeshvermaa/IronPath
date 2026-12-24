"use client";

import { useEffect, useState } from "react";
import { unchecked } from "../lib/day";
import { pagesKept } from "../lib/keepPages";

/** Said above what this device kept: since when it was not checked, and that a reload needs a signal, unless the page itself is kept too. */
export function Unchecked({ at, tz, waiting, goOn }: { at: Date; tz: string; waiting: boolean; goOn: boolean }) {
  const [kept, setKept] = useState(false);
  useEffect(() => {
    let on = true;
    void pagesKept().then((k) => on && setKept(k));
    return () => void (on = false);
  }, []);
  return <p role="status">{unchecked(at, tz, waiting)}{goOn && " You can go on logging."}{!kept && " Reloading this page needs a signal."}</p>;
}
