import { defineStore } from "pinia";
import { baseKey, useBackendStore } from "~/stores/backend";
import { fetchBranding } from "~/utils/api";
import type { Branding } from "~/types/api";

/** Shipped fallback brand for a deployment whose `Site` carries no `site_name` (§V122). */
export const BRAND_FALLBACK = "BackOne Central";

/** Bundled fallbacks: an unset slot keeps the shipped BackOne asset (§V99). */
const DEFAULTS: Branding = {
  title: null,
  logo_url: null,
  logo_dashboard_url: null,
  favicon_url: null,
};

function activeBase(): string {
  return baseKey(useBackendStore().apiBase);
}

export const useBrandingStore = defineStore("branding", {
  state: () => ({
    /** V162: brand travels with the tenant, so it is keyed by backend base. */
    dataByBase: {} as Record<string, Branding>,
    _initByBase: {} as Record<string, Promise<void> | undefined>,
  }),
  getters: {
    data: () => useBrandingStore().dataByBase[activeBase()] ?? DEFAULTS,
    title: () => useBrandingStore().data.title,
    logo: () => useBrandingStore().data.logo_url || "/images/backone-logo.svg",
    logoDashboard: () => useBrandingStore().data.logo_dashboard_url || "/images/backone-logo.svg",
    favicon: () => useBrandingStore().data.favicon_url || "/images/backone-logo.svg",
  },
  actions: {
    /** One unauthenticated fetch per backend; a failure keeps the fallbacks. */
    async ensureInit() {
      const backend = useBackendStore();
      await backend.ensureInit();
      const base = baseKey(backend.apiBase);
      const cached = this._initByBase[base];
      if (cached) return cached;
      const run = (async () => {
        try {
          // Cross-origin: the payload must come from the selected backend's host.
          this.dataByBase[base] = { ...DEFAULTS, ...(await fetchBranding()) };
        } catch {
          this.dataByBase[base] = { ...DEFAULTS };
        }
      })();
      this._initByBase[base] = run;
      return run;
    },
    /** Re-read the active backend's brand after a write (settings/branding). */
    reset() {
      const base = activeBase();
      delete this.dataByBase[base];
      delete this._initByBase[base];
    },
  },
});
