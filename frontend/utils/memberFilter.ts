/** V186: SPA member list network filter persisted per backend origin. */
export const NETWORK_FILTER_ALL = "all";

export function networkFilterStorageKey(base: string): string {
  return `membersNetworkFilter:${base}`;
}

export function readNetworkFilter(
  base: string,
  storage: Pick<Storage, "getItem"> = localStorage,
): string {
  try {
    return storage.getItem(networkFilterStorageKey(base)) || NETWORK_FILTER_ALL;
  } catch {
    return NETWORK_FILTER_ALL;
  }
}

export function writeNetworkFilter(
  base: string,
  value: string,
  storage: Pick<Storage, "setItem" | "removeItem"> = localStorage,
): void {
  try {
    if (!value || value === NETWORK_FILTER_ALL) {
      storage.removeItem(networkFilterStorageKey(base));
    } else {
      storage.setItem(networkFilterStorageKey(base), value);
    }
  } catch {
    /* storage unavailable: filter stays session-local */
  }
}

/** Restore target: a saved id only applies while it is an org-visible network. */
export function resolveNetworkFilter(saved: string, networkIds: string[]): string {
  return saved && saved !== NETWORK_FILTER_ALL && networkIds.includes(saved)
    ? saved
    : NETWORK_FILTER_ALL;
}
