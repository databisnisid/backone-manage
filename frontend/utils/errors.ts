/** Human text from an API refusal body (SPEC §C, V124).
 *
 *  Dependency-free so `errors.check.ts` can run it under plain node: the
 *  `ApiError` wrapper is duck-typed instead of imported, which keeps this
 *  module out of the `stores/backend` import cycle.
 */

/** A refusal body: `{error, rule}` from the write views, or a bare message. */
type Body = { rule?: unknown; error?: unknown };

/** The refusal body, unwrapping `ApiError.data` when that is what arrived. */
function bodyOf(e: unknown): Body | null {
  const raw =
    e !== null && typeof e === "object" && "data" in e
      ? (e as { data: unknown }).data
      : e;
  if (typeof raw === "string") return { error: raw };
  return raw !== null && typeof raw === "object" ? (raw as Body) : null;
}

/** The machine-readable rule code on a refusal body, else `null`. */
export function ruleCode(e: unknown): string | null {
  const rule = bodyOf(e)?.rule;
  return typeof rule === "string" ? rule : null;
}

/** The `error` member of a refusal body as text, else `null`. */
export function errorText(e: unknown): string | null {
  const detail = bodyOf(e)?.error;
  return typeof detail === "string" ? detail : null;
}

/** Human text from a write refusal: the rule sentence, else the field errors. */
export function ruleMessage(e: unknown): string {
  const body = bodyOf(e);
  if (!body) return "Request failed";
  const rule = body.rule;
  if (rule === "superuser_no_member_write") {
    return "A superuser cannot write members (platform operator, not tenant).";
  }
  if (rule && rule !== "perm_missing") return `Denied: ${String(rule)}`;
  const detail = body.error;
  if (typeof detail === "string") return detail;
  if (detail !== null && typeof detail === "object") {
    return Object.values(detail).flat().join(" ") || "Request failed";
  }
  return "Request failed";
}
