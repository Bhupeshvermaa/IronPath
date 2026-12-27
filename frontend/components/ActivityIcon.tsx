// The canvas's own line icons (23 Dec 2026, Log cardio).
const PATHS: Record<string, string> = {
  walk: "M13 4.5a1.5 1.5 0 1 0 0 .1M12 8l-2 6 3 3v5M10 14l-3 7M12 8l4 4 3 1",
  incline_walk: "M3 22L23 12M12 6a1.5 1.5 0 1 0 0 .1M11 9l-1 5 2 2v3M10 14l-2 4",
  run: "M15 4.5a1.5 1.5 0 1 0 0 .1M8 10l4-2 3 3 3 1M12 8l-2 6 4 3-1 5M10 14l-5 2",
  cycle: "M6 18a4 4 0 1 0 0 .1M20 18a4 4 0 1 0 0 .1M6 18l4-8h6l4 8M10 10l3 8M14 6h3",
  swim: "M3 18c2 0 2-1.5 4-1.5s2 1.5 4 1.5 2-1.5 4-1.5 2 1.5 4 1.5 2-1.5 4-1.5M8 13l5-5 3 3M18 8a1.5 1.5 0 1 0 0 .1",
  cross_trainer: "M5 22h16M8 22l3-12M18 22l-3-12M9 4l2 6h4l2-6M13 4v6",
  stair: "M3 22h5v-5h5v-5h5V7h5",
  other: "M5 13a1.5 1.5 0 1 0 0 .1M13 13a1.5 1.5 0 1 0 0 .1M21 13a1.5 1.5 0 1 0 0 .1",
};
export const ActivityIcon = ({ activity }: { activity: string }) => (
  <svg aria-hidden="true" width="26" height="26" viewBox="0 0 26 26" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d={PATHS[activity]} /></svg>
);
