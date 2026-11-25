/** Self-check the shared timestamp formatters (SPEC §V70/V72/V73).
 *  Run: node --experimental-strip-types frontend/utils/format.check.ts */
import assert from "node:assert/strict";
import { fmtDate, fmtDateTime, fmtRelative } from "./format.ts";

const P = "—";

// V72: the copied helpers threw here. `if (!value)` let NaN reach rtf.format().
for (const bad of [null, undefined, "", "junk"]) {
  assert.equal(fmtRelative(bad, 0), P, `fmtRelative(${JSON.stringify(bad)})`);
  assert.equal(fmtDateTime(bad), P, `fmtDateTime(${JSON.stringify(bad)})`);
  assert.equal(fmtDate(bad), P, `fmtDate(${JSON.stringify(bad)})`);
}
// The old ladder's guard, verbatim, to prove the bug was real:
assert.throws(
  () => new Intl.RelativeTimeFormat("en", { numeric: "auto" }).format(NaN, "second"),
  RangeError,
);
assert.equal(new Date("junk").toLocaleString(), "Invalid Date");

// V73: `now` is a parameter, so the same value reads differently as time passes.
const t = new Date(2026, 0, 1, 12, 0, 0).toISOString();
const tMs = new Date(t).getTime();
assert.equal(fmtRelative(t, tMs), "now");
assert.equal(fmtRelative(t, tMs + 45_000), "45 seconds ago");
assert.equal(fmtRelative(t, tMs + 5 * 60_000 - 20_000), "5 minutes ago");
assert.equal(fmtRelative(t, tMs + 3 * 3600_000), "3 hours ago");
assert.equal(fmtRelative(t, tMs - 86_400_000), "tomorrow");
// Sub-minute boundary is the branch that throws when unguarded.
assert.equal(fmtRelative(t, tMs + 1_000), "1 second ago");

// V74: table pages pass `undefined`; that must be tolerated, not typed away.
const asUndef: string | undefined = undefined;
assert.equal(fmtDateTime(asUndef), P);

// Output parity with the helpers these replace (T48: "without changing their output").
const iso = "2026-03-04T05:06:07Z";
assert.equal(fmtDateTime(iso), new Date(iso).toLocaleString());
assert.equal(fmtDate(iso), new Date(iso).toLocaleDateString());

console.log("format: all checks passed");
