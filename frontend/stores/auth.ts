import { defineStore } from "pinia";
import type { MeResponse } from "~/types/api";
import { baseKey, useBackendStore } from "~/stores/backend";
import { api } from "~/utils/api";

/** The base whose state the UI reads right now — `""` before any backend is selected. */
function activeBase(): string {
  return baseKey(useBackendStore().apiBase);
}

export const useAuthStore = defineStore("auth", {
  state: () => ({
    /** V162: one entry per live backend, so switching tenants re-reads rather than reloads. */
    meByBase: {} as Record<string, MeResponse | null>,
    loadedByBase: {} as Record<string, boolean>,
  }),
  getters: {
    loggedIn: () => !!useAuthStore().me,
    me: (s) => s.meByBase[activeBase()] ?? null,
    loaded: (s) => s.loadedByBase[activeBase()] === true,
    orgName: () => useAuthStore().me?.organization?.name ?? "",
    /** V162/V127: the switcher labels each live tenant by its own org, not the active one. */
    orgNameFor: (s) => (base: string) => s.meByBase[base]?.organization?.name ?? "",
    isSuperuser: () => !!useAuthStore().me?.is_superuser,
  },
  actions: {
    async fetchMe() {
      const backend = useBackendStore();
      await backend.ensureInit();
      const base = activeBase();
      if (!backend.selected) {
        this.meByBase[base] = null;
        this.loadedByBase[base] = true;
        return;
      }
      try {
        this.meByBase[base] = await api<MeResponse>("/api/app/me/");
        // Verified server-side, so a reload rebuilds the switcher from truth, not a guess.
        backend.addSession(base);
      } catch {
        this.meByBase[base] = null;
        backend.removeSession(base);
      } finally {
        this.loadedByBase[base] = true;
      }
    },
    /** V163: drop one backend's cached identity; others keep theirs. */
    clearBase(url: string) {
      const base = baseKey(url);
      delete this.meByBase[base];
      delete this.loadedByBase[base];
    },
    clear() {
      this.meByBase = {};
      this.loadedByBase = {};
    },
  },
});

/** Router guard — redirect unauthenticated users to login preserving next. */
export async function requireAuth(): Promise<boolean> {
  const auth = useAuthStore();
  if (!auth.loaded) {
    await auth.fetchMe();
  }
  if (!auth.loggedIn) redirectToLogin();
  return auth.loggedIn;
}

function redirectToLogin() {
  const next = encodeURIComponent(window.location.pathname + window.location.search);
  window.location.assign(`/login/?next=${next}`);
}
