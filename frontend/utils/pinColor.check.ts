/** Self-check for shared map pin color: dashboard precedence wins.
 * Run: node --experimental-strip-types frontend/utils/pinColor.check.ts */
import assert from "node:assert/strict";
import { pinColor } from "./pinColor.ts";

assert.equal(pinColor({ is_new: 1, is_problem: 1, is_online: 1 }), "#0ea5e9");
assert.equal(pinColor({ is_new: 0, is_problem: 1, is_online: 1 }), "#dc2626");
assert.equal(pinColor({ is_new: 0, is_problem: 0, is_online: 1 }), "#16a34a");
assert.equal(pinColor({ is_new: 0, is_problem: 0, is_online: 0 }), "#64748b");

console.log("pinColor: all checks passed");
