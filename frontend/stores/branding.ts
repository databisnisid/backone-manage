import { defineStore } from "pinia";
import { useBackendStore } from "~/stores/backend";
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

export const useBrandingStore = defineStore("branding", {
  state: () => ({
    data: { ...DEFAULTS } as Branding,
    _initPromise: null as Promise<void> | null,
  }),
  getters: {
    title: (s) => s.data.title,
    logo: (s) => s.data.logo_url || "/images/backone-logo.svg",
    logoDashboard: (s) => s.data.logo_dashboard_url || "/images/backone-logo.svg",
    favicon: (s) => s.data.favicon_url || "/images/backone-logo.svg",
  },
  actions: {
    /** One unauthenticated fetch per backend; a failure keeps the fallbacks. */
    async ensureInit() {
      if (this._initPromise) return this._initPromise;
      this._initPromise = (async () => {
        // Cross-origin: the payload must come from the selected backend's host.
        await useBackendStore().ensureInit();
        try {
          this.data = { ...DEFAULTS, ...(await fetchBranding()) };
        } catch {
          this.data = { ...DEFAULTS };
        }
      })();
      return this._initPromise;
    },
    reset() {
      this.data = { ...DEFAULTS };
      this._initPromise = null;
    },
  },
});
