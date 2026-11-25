/** Shared timestamp formatting (SPEC §V70). Every SPA timestamp goes through here:
 *  one ladder, one locale format, one placeholder. Pure — no Vue, no clock of its
 *  own — so `format.check.ts` can run it under plain node. */

const PLACEHOLDER = "—";
const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 31536000],
  ["month", 2592000],
  ["day", 86400],
  ["hour", 3600],
  ["minute", 60],
];

/** null / "" / unparsable → NaN, which every formatter turns into the placeholder.
 *  V72: `rtf.format(NaN)` throws RangeError and `new Date(x).toLocaleString()`
 *  returns the literal "Invalid Date", so the check has to happen here. */
function toMs(value: string | null | undefined): number {
  return value ? new Date(value).getTime() : NaN;
}

export function fmtDateTime(value: string | null | undefined): string {
  const t = toMs(value);
  return Number.isNaN(t) ? PLACEHOLDER : new Date(t).toLocaleString();
}

export function fmtDate(value: string | null | undefined): string {
  const t = toMs(value);
  return Number.isNaN(t) ? PLACEHOLDER : new Date(t).toLocaleDateString();
}

/** V73: `now` is a parameter, not `Date.now()`, so a ticking ref makes the label
 *  advance while the tab stays open. Defaults keep one-shot callers simple. */
export function fmtRelative(
  value: string | null | undefined,
  now: number = Date.now(),
): string {
  const t = toMs(value);
  if (Number.isNaN(t)) return PLACEHOLDER;
  const seconds = Math.round((t - now) / 1000);
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return rtf.format(Math.round(seconds / size), unit);
  }
  return rtf.format(seconds, "second");
}
