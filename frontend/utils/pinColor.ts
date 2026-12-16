/** Pin color keeps the dashboard precedence (NEW > PROBLEM > ONLINE > OFFLINE)
 *  while the legend only splits presence: ONLINE / OFFLINE. */
export function pinColor(m: { is_new?: number; is_problem?: number; is_online?: number }): string {
  if (m.is_new) return "#0ea5e9";
  if (m.is_problem) return "#dc2626";
  return m.is_online ? "#16a34a" : "#64748b";
}
