/** V73: a reactive clock for relative timestamps, so "5 minutes ago" advances
 *  while the tab stays open. Shared by every page that renders `fmtRelative` —
 *  one interval per page, cleared on unmount. Nuxt auto-imports `composables/`. */
export function useNow(intervalMs = 60_000) {
  const now = ref(Date.now());
  let timer: number | undefined;
  onMounted(() => {
    timer = setInterval(() => (now.value = Date.now()), intervalMs);
  });
  onUnmounted(() => clearInterval(timer));
  return now;
}
