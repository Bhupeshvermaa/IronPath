// Days and times of what is logged, always in the profile's timezone: the server files a meal under that day, whatever the device's clock says.
// A day is "2026-12-23"; such strings compare in the right order.

/** The server refuses a meal more than 7 × 24 hours old, so any time on today and the 6 days before it can still be saved. */
export const DAYS_BACK = 6;

const atNoon = (day: string) => new Date(`${day}T12:00:00Z`);
export const shiftDay = (day: string, by: number) => new Date(atNoon(day).getTime() + by * 86_400_000).toISOString().slice(0, 10);

/** The day asked for in the address, or today when it is missing, not a date, in the future or too long ago. */
export function chosenDay(asked: string | null, today: string): string {
  if (!asked || !/^\d{4}-\d{2}-\d{2}$/.test(asked) || Number.isNaN(atNoon(asked).getTime()) || shiftDay(asked, 0) !== asked) return today;
  return asked > today || asked < shiftDay(today, -DAYS_BACK) ? today : asked;
}

export const longDay = (day: string) =>
  atNoon(day).toLocaleDateString("en-IN", { timeZone: "UTC", weekday: "long", day: "numeric", month: "long" });
/** "22 Dec", with the year when it is not this one. */
export const shortDay = (day: string, today: string) =>
  `${Number(day.slice(8))} ${atNoon(day).toLocaleDateString("en-IN", { timeZone: "UTC", month: "short" })}${day.slice(0, 4) === today.slice(0, 4) ? "" : ` ${day.slice(0, 4)}`}`;
export const dayName = (day: string, today: string) => (day === today ? "Today" : day === shiftDay(today, -1) ? "Yesterday" : null);

/** The day and "HH:MM" of a moment on a clock in tz. */
export function localAt(at: Date, tz: string): { day: string; time: string } {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-GB", {
    timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).formatToParts(at).map((x) => [x.type, x.value]));
  return { day: `${p.year}-${p.month}-${p.day}`, time: `${p.hour}:${p.minute}` };
}

/** The moment a clock in tz shows this day and time. */
export function momentOf(day: string, time: string, tz: string): Date {
  const wanted = Date.parse(`${day}T${time}:00Z`);
  let at = wanted;
  for (let i = 0; i < 2; i++) { // twice: the first step can cross a change of the clocks
    const got = localAt(new Date(at), tz);
    at += wanted - Date.parse(`${got.day}T${got.time}:00Z`);
  }
  return new Date(at);
}

export const clock = (iso: string, tz: string) => new Date(iso).toLocaleTimeString("en-IN", { timeZone: tz, hour: "numeric", minute: "2-digit" });

/** Today has no day in its address, so a tab left open overnight shows the new day. */
export const dayHref = (page: string, day: string, today: string) => (day === today ? page : `${page}?day=${day}`);
export const foodHref = (day: string, today: string) => dayHref("/food", day, today);

/** Said above what this device kept, with the day when that is not today. */
export function unchecked(at: Date, tz: string, waiting: boolean): string {
  const { day } = localAt(at, tz);
  return `${waiting ? "No answer yet" : "No signal"}: not checked since ${day === localAt(new Date(), tz).day ? "" : `${longDay(day)}, `}${clock(at.toISOString(), tz)}.`;
}
