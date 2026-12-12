import { defineStore } from "pinia";

interface BackendServer {
  label: string;
  url: string;
}

const STORAGE_KEY = "selectedBackend";
/** V162: the switcher lists sessions that outlive a reload; the cookie does, so must the list. */
const SESSIONS_KEY = "backendSessions";
/** V161: two live tenants, never three. */
export const MAX_SESSIONS = 2;

/** Every key in this store and in api/auth/branding is the base with its trailing slash gone. */
export function baseKey(url: string): string {
  return url.replace(/\/$/, "");
}

export const useBackendStore = defineStore("backend", {
  state: () => ({
    servers: [] as BackendServer[],
    selected: null as BackendServer | null,
    /** V158: both off unless `/env.json` says otherwise; a parse failure is off, never half on. */
    multiBackend: false,
    autoProbe: false,
    /** V162/V163: bases holding a live session, in the order they were opened. */
    sessions: [] as string[],
    _initPromise: null as Promise<void> | null,
  }),
  getters: {
    apiBase: (s) => s.selected?.url ?? "",
    isLoggedIn: (s) => !!s.selected,
  },
  actions: {
    /** Fetch server list from runtime config.json and env.json, then restore or auto-select. */
    async init() {
      const base = useRouter().options.base || "/";
      try {
        const res = await fetch(`${base}config.json`);
        if (res.ok) this.servers = await res.json();
      } catch {
        this.servers = [];
      }
      // V158: `response.ok` alone cannot tell env.json from the history fallback's HTML shell.
      try {
        const res = await fetch(`${base}env.json`, { cache: "no-store" });
        const ct = res.headers.get("content-type") ?? "";
        if (res.ok && ct.includes("application/json")) {
          const env = await res.json();
          this.multiBackend = env?.multi_backend === true;
          this.autoProbe = env?.auto_probe === true;
        }
      } catch {
        /* both stay false */
      }
      // Sessions survive a reload only if remembered: the cookie does, the store does not.
      try {
        const savedSessions: unknown = JSON.parse(localStorage.getItem(SESSIONS_KEY) || "[]");
        if (Array.isArray(savedSessions)) {
          this.sessions = savedSessions.filter(
            (s): s is string => typeof s === "string" && this.servers.some((x) => baseKey(x.url) === s),
          );
        }
      } catch {
        this.sessions = [];
      }
      // Restore last selection from localStorage
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) {
        const match = this.servers.find((s) => s.url === saved);
        if (match) this.selected = match;
      }
      // Single-server deployment: auto-select if nothing saved
      if (!this.selected && this.servers.length === 1) {
        this.selected = this.servers[0];
      }
    },
    /** Ensure init has run (idempotent, caches promise). */
    async ensureInit() {
      if (this._initPromise) return this._initPromise;
      this._initPromise = this.init();
      return this._initPromise;
    },
    select(url: string) {
      const server = this.servers.find((s) => s.url === url);
      if (!server) throw new Error(`Unknown backend: ${url}`);
      // V168: two candidates on one host share `sessionid`, so isolation is impossible.
      const host = new URL(server.url).host;
      const twin = this.servers.find((s) => s !== server && new URL(s.url).host === host);
      if (twin) {
        throw new Error(
          `config.json lists ${host} twice (${server.label}, ${twin.label}) — two servers must differ in host.`,
        );
      }
      this.selected = server;
      localStorage.setItem(STORAGE_KEY, server.url);
    },
    /** V161: asked before any credential leaves the browser. */
    canAddSession(url: string) {
      const key = baseKey(url);
      return this.sessions.includes(key) || this.sessions.length < MAX_SESSIONS;
    },
    addSession(url: string) {
      const key = baseKey(url);
      if (!this.sessions.includes(key)) this.sessions.push(key);
      this.saveSessions();
    },
    removeSession(url: string) {
      const key = baseKey(url);
      this.sessions = this.sessions.filter((s) => s !== key);
      this.saveSessions();
    },
    saveSessions() {
      localStorage.setItem(SESSIONS_KEY, JSON.stringify(this.sessions));
    },
    /** Logout of every backend: forget the active server too. */
    clear() {
      this.selected = null;
      this.sessions = [];
      localStorage.removeItem(STORAGE_KEY);
      localStorage.removeItem(SESSIONS_KEY);
    }
  },
});
