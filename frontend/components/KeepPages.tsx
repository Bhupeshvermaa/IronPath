"use client";

import { useEffect } from "react";
import { keepPages } from "../lib/keepPages";

export function KeepPages() {
  useEffect(() => void keepPages(), []);
  return null;
}
