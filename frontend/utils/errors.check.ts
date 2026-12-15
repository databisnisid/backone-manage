/** Self-check the refusal-message helpers (SPEC §C, V124).
 *  Run: node --experimental-strip-types frontend/utils/errors.check.ts */
import assert from "node:assert/strict";
import { errorText, ruleCode, ruleMessage } from "./errors.ts";

// The bug: `members/index.vue` called `ruleMessage` with no definition in scope,
// so the catch block threw ReferenceError and the 400/403 never reached the UI.
assert.equal(
  ruleMessage({ error: "not allowed", rule: "superuser_no_member_write" }),
  "A superuser cannot write members (platform operator, not tenant).",
);
// An `ApiError` wrapper is unwrapped by duck-typing, not by import.
assert.equal(
  ruleMessage({ data: { error: "not allowed", rule: "quota_exceeded" }, message: "x" }),
  "Denied: quota_exceeded",
);
// Field errors read as one sentence, not as JSON (V137).
assert.equal(
  ruleMessage({ error: { ipaddress: ["Wrong Format"] } }),
  "Wrong Format",
);
assert.equal(
  ruleMessage({ error: { network_id: ["Required"], member_id: ["Required"] } }),
  "Required Required",
);
// A bare string, and the shapes that carry no message at all.
assert.equal(ruleMessage("network has members"), "network has members");
assert.equal(ruleMessage({}), "Request failed");
assert.equal(ruleMessage(null), "Request failed");
assert.equal(ruleMessage(new Error("boom")), "Request failed");

assert.equal(ruleCode({ error: "x", rule: "license_invalid" }), "license_invalid");
assert.equal(ruleCode({ error: "x" }), null);
assert.equal(ruleCode(null), null);
assert.equal(errorText({ error: "controller refused delete" }), "controller refused delete");
assert.equal(errorText({ error: { ipaddress: ["Wrong Format"] } }), null);
assert.equal(errorText(null), null);

console.log("errors.check.ts: ok");
