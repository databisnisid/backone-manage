import type { Member, MemberList } from "~/types/api";

/** V138-V143/V147/V154: one poller primitive for every dynamic surface.
 *  Ticks pause while the tab is hidden, fire once on return, and swallow their
 *  own failures so a 500 never blanks a screen. */
export function usePolledResource(tick: () => Promise<void>, skip?: () => boolean) {
  const config = useRuntimeConfig();
  const seconds = Number(config.public.membersRefreshInterval);
  // V140: a non-finite or non-positive value falls back instead of polling tight.
  const intervalMs = (Number.isFinite(seconds) && seconds > 0 ? seconds : 300) * 1000;
  let timer: number | undefined;

  const run = async () => {
    if (document.hidden) return;
    if (skip?.()) return;
    try {
      await tick();
    } catch {
      /* V141: a failed tick is invisible; the next one keeps its schedule. */
    }
  };
  const onVisible = () => {
    if (!document.hidden) void run();
  };

  onMounted(() => {
    timer = setInterval(() => void run(), intervalMs);
    document.addEventListener("visibilitychange", onVisible);
  });
  onUnmounted(() => {
    clearInterval(timer);
    document.removeEventListener("visibilitychange", onVisible);
  });

  return { refresh: run };
}

/** V138: copy only the server-derived fields a row renders — `ssh_url`/`web_url`
 *  are computed from `is_online` server-side, so a badge-only merge leaves a
 *  dead RTTY link on an offline row. */
export function mergeMemberRow(into: Member, from: Member) {
  into.is_online = from.is_online;
  into.is_problem = from.is_problem;
  into.problem_string = from.problem_string;
  into.ssh_url = from.ssh_url;
  into.web_url = from.web_url;
}

/** V147/V148: the list tick re-reads the visible page only, never the tenant. */
export function usePolledMembers(
  onRows: (rows: Member[]) => void,
  skip?: () => boolean,
  query: () => string = () => "",
) {
  return usePolledResource(async () => {
    const body = await api<MemberList>(`/api/app/members/${query()}`);
    onRows(body.rows);
  }, skip);
}
