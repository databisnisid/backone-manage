export class ApiError extends Error {
  data: unknown;
  constructor(message: string, data: unknown) {
    super(message);
    this.data = data;
  }
}

/** Human text from an API failure; field errors flatten to `field: msg; …`. */
export function apiErrorText(e: unknown): string {
  const data: unknown = e instanceof ApiError ? e.data : e;
  if (typeof data === "string") return data;
  if (typeof data !== "object" || data === null) return "Save failed";
  const detail = "error" in data ? data.error : data;
  if (typeof detail === "string") return detail;
  if (typeof detail === "object" && detail !== null) {
    return Object.entries(detail)
      .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : String(v)}`)
      .join("; ");
  }
  return "Save failed";
}

import { baseKey, useBackendStore } from "~/stores/backend";
import type { Controller, WebFilter, WebFilterOrg, WebFilterMember, ZabbixConfig, MonitorRule, MonitorItem, MonitorHistoryRow, HSUser, HSNode, HSPreauthkey, LicenseItem, OrgWithDevices, GroupOrg, SiteItem, Branding } from "~/types/api";
import type { Route, NetworkDetail, NetworkRules, AccessLogs, MemberWritable, ControllerMemberOption, MqttList, MqttTelemetryRow, RuleMode, RuleValidation, RuleCheatsheet, TemplateConfig } from "~/types/api";
// CSRF tokens, one per backend base: up to two live tenants share this module (V162).
const csrfTokens = new Map<string, string>();

/** Capture the token `config/middlewares.py` puts on every response. */
function captureCsrfToken(res: Response, base: string) {
  const h = res.headers.get("x-csrftoken");
  if (h) csrfTokens.set(base, h);
}

/** The token for `base`, fetched once from `/api/app/me/` (any response carries it). */
export async function csrfFor(base: string): Promise<string> {
  const cached = csrfTokens.get(base);
  if (cached) return cached;
  const res = await fetch(`${base}/api/app/me/`, { credentials: "include" });
  captureCsrfToken(res, base);
  return csrfTokens.get(base) ?? "";
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const backend = useBackendStore();
  if (!backend.selected) throw new Error("No backend selected");

  const base = backend.apiBase.replace(/\/$/, "");
  const headers = new Headers(init.headers);
  const isForm = init.body instanceof FormData || init.body instanceof URLSearchParams;
  if (init.body && !isForm && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (init.method && init.method !== "GET" && init.method !== "HEAD") {
    const token = await csrfFor(base);
    if (token) headers.set("X-CSRFToken", token);
  }
  const res = await fetch(`${base}${path}`, { credentials: "include", ...init, headers });
  captureCsrfToken(res, base);
  if (res.status === 401) {
    // session expired — redirect to our login page
    const next = encodeURIComponent(window.location.pathname + window.location.search);
    window.location.assign(`/login/?next=${next}`);
    throw new Error("unauthorized");
  }
  if (res.status === 404) throw new Error("not found");
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    throw new ApiError(`API ${res.status} ${path}`, errBody);
  }
  return res.json() as Promise<T>;
}
export type LoginFailure =
  | "rejected"
  | "origin"
  | "lockout"
  | "manual"
  | "unreachable"
  | "cap";

export type LoginResult =
  | { ok: true; base: string }
  | { ok: false; reason: LoginFailure };

/** V167: each measured outcome gets its own sentence, never another class's. */
export function loginFailureText(reason: LoginFailure): string {
  switch (reason) {
    case "origin":
      return "This server rejects requests from this SPA's origin — add the origin to its ADDITIONAL_DOMAINS.";
    case "lockout":
      return "Account locked by the server after too many attempts (Axes, 2 hours). Try again later.";
    case "manual":
      return "That server needs 2FA or email login — open it from the Server list.";
    case "unreachable":
      return "Server unreachable — check it is online and allows this origin.";
    case "cap":
      return "Maximum 2 servers at once — log out of one first.";
    default:
      return "Invalid username or password";
  }
}

/** V160: session presence is read from the body, never the status — an anonymous
 *  `/me/` is a 302 that `fetch` follows into a 200 `text/html` login page. */
async function sessionIsLive(base: string, username: string): Promise<boolean> {
  const res = await fetch(`${base}/api/app/me/`, { credentials: "include" });
  captureCsrfToken(res, base);
  const ct = res.headers.get("content-type") ?? "";
  if (!res.ok || !ct.includes("application/json")) return false;
  try {
    const body = await res.json();
    // V160: a session the browser already held on this host must not answer for user A.
    return body?.user?.username === username;
  } catch {
    return false;
  }
}

/** V162: a remembered session is only a slot while the backend still answers as that user. */
async function sessionRestored(base: string): Promise<boolean> {
  const res = await fetch(`${base}/api/app/me/`, { credentials: "include" });
  captureCsrfToken(res, base);
  const ct = res.headers.get("content-type") ?? "";
  if (!res.ok || !ct.includes("application/json")) return false;
  try {
    const body = await res.json();
    return !!body?.user?.username;
  } catch {
    return false;
  }
}

/** One credential attempt against one backend, classified by measurement (V165-V167). */
async function attemptLogin(
  base: string,
  username: string,
  password: string,
  remember: boolean,
): Promise<{ ok: true } | { ok: false; reason: LoginFailure }> {
  // V165: a backend whose login page resolves to /two/ or /custom/ cannot be probed:
  // its plain POST authenticates the first factor and mints a sessionid regardless.
  let entry: Response;
  try {
    entry = await fetch(`${base}/login/`, { credentials: "include" });
  } catch {
    return { ok: false, reason: "unreachable" };
  }
  let path = "/login/";
  try {
    path = new URL(entry.url || `${base}/login/`).pathname;
  } catch {
    /* keep the default */
  }
  if (/\/(two|custom)\//.test(path)) return { ok: false, reason: "manual" };

  const token = await csrfFor(base);
  if (!token) return { ok: false, reason: "unreachable" };

  const body = new URLSearchParams({ csrfmiddlewaretoken: token, username, password });
  if (remember) body.append("remember", "on");

  let res: Response;
  try {
    res = await fetch(`${base}/login/`, {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-CSRFToken": token,
      },
      body: body.toString(),
    });
  } catch {
    return { ok: false, reason: "unreachable" };
  }
  captureCsrfToken(res, base);
  // V167: a lockout is terminal and is not a password verdict; a 403 is CSRF/origin.
  if (res.status === 429) return { ok: false, reason: "lockout" };
  if (res.status === 403) return { ok: false, reason: "origin" };
  return (await sessionIsLive(base, username)) ? { ok: true } : { ok: false, reason: "rejected" };
}

/** Dropdown login: one backend, the selected one. */
export async function loginToBackend(
  username: string,
  password: string,
  remember = false,
): Promise<LoginResult> {
  const backend = useBackendStore();
  if (!backend.selected) throw new Error("No backend selected");
  const base = backend.apiBase.replace(/\/$/, "");
  // V161: the cap is checked before any credential leaves the browser.
  if (!backend.canAddSession(base)) return { ok: false, reason: "cap" };
  const r = await attemptLogin(base, username, password, remember);
  if (r.ok) backend.addSession(base);
  return r.ok ? { ok: true, base } : r;
}

/** V158/V159: serial over `config.json`, first winner wins, lockout ends the probe. */
export async function probeLogin(
  username: string,
  password: string,
  remember = false,
): Promise<LoginResult> {
  const backend = useBackendStore();
  await backend.ensureInit();
  const seen = new Set<LoginFailure>();
  // A reloaded cookie is not proof: drop remembered sessions this backend no longer honours.
  const held = backend.sessions.slice();
  for (const base of held) {
    if (!(await sessionRestored(base))) backend.removeSession(base);
  }
  // V161: nothing to probe — every candidate already holds one of the two sessions.
  if (backend.servers.every((s) => backend.sessions.includes(baseKey(s.url)))) {
    return { ok: false, reason: "cap" };
  }

  for (const server of backend.servers) {
    const base = baseKey(server.url);
    if (backend.sessions.includes(base)) continue;
    if (!backend.canAddSession(base)) {
      seen.add("cap");
      break;
    }
    const r = await attemptLogin(base, username, password, remember);
    if (r.ok) {
      backend.select(base);
      backend.addSession(base);
      return { ok: true, base };
    }
    seen.add(r.reason);
    if (r.reason === "lockout") break;
  }

  // V164: name the cause that is not a credential verdict before the generic one.
  const reason: LoginFailure = seen.has("lockout")
    ? "lockout"
    : seen.has("manual")
      ? "manual"
      : seen.has("origin")
        ? "origin"
        : seen.has("cap")
          ? "cap"
          : seen.has("unreachable")
            ? "unreachable"
            : "rejected";
  return { ok: false, reason };
}

/** V163: logout reaches the named backend's own host, with that backend's token. */
export async function logoutBackend(base: string): Promise<void> {
  const token = await csrfFor(base);
  try {
    await fetch(`${base}/accounts/logout/`, {
      method: "POST",
      credentials: "include",
      headers: { "X-CSRFToken": token },
      redirect: "manual",
    });
  } catch {
    // local state is cleared by the caller either way
  }
  csrfTokens.delete(base);
}


export function fetchRoutes(networkId: string): Promise<Route[]> {
  return api<Route[]>(`/api/app/networks/${networkId}/routes/`);
}

export function createRoute(networkId: string, ipNetwork: string, gateway: string | null): Promise<Route> {
  return api<Route>(`/api/app/networks/${networkId}/routes/`, {
    method: "POST",
    body: JSON.stringify({ ip_network: ipNetwork, gateway }),
  });
}

export function updateRoute(networkId: string, ipNetwork: string, data: { ip_network?: string; gateway?: string | null }): Promise<Route> {
  return api<Route>(`/api/app/networks/${networkId}/routes/${encodeURIComponent(ipNetwork)}/`, {
    method: "PUT",
    body: JSON.stringify(data),
  });
}

export function deleteRoute(networkId: string, ipNetwork: string): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/networks/${networkId}/routes/${encodeURIComponent(ipNetwork)}/`, {
    method: "DELETE",
  });
}

export function fetchNetworkDetail(networkId: string): Promise<NetworkDetail> {
  return api<NetworkDetail>(`/api/app/networks/${networkId}/`);
}

export function fetchNetworkRules(networkId: string): Promise<NetworkRules> {
  return api<NetworkRules>(`/api/app/networks/${networkId}/rules/`);
}

export function updateNetworkRules(
  networkId: string,
  data: {
    name?: string;
    rules_definition?: string;
    is_block_rule: boolean;
    mode: RuleMode;
    template_config?: TemplateConfig;
  },
): Promise<NetworkRules> {
  return api<NetworkRules>(`/api/app/networks/${networkId}/rules/`, {
    method: "PUT",
    body: JSON.stringify(data),
  });
}

export function fetchRulesCheatsheet(): Promise<RuleCheatsheet> {
  return api<RuleCheatsheet>("/api/app/rules/cheatsheet/");
}

// Compile-only dry run: writes nothing, pushes nothing (SPEC V63/V67).
export function validateNetworkRules(
  networkId: string,
  data: { rules_definition?: string; is_block_rule?: boolean; mode?: RuleMode; template_config?: TemplateConfig },
): Promise<RuleValidation> {
  return api<RuleValidation>(`/api/app/networks/${networkId}/rules/validate/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function createNetwork(data: { name: string; description?: string; ip_allocation?: string; is_public?: boolean }): Promise<NetworkDetail> {
  return api<NetworkDetail>("/api/app/networks/create/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateNetwork(networkId: string, data: { name?: string; description?: string; ip_allocation?: string; dns_domain?: string; dns_servers?: string }): Promise<NetworkDetail> {
  return api<NetworkDetail>(`/api/app/networks/${networkId}/update/`, {
    method: "PUT",
    body: JSON.stringify(data),
  });
}

export function deleteNetwork(networkId: string): Promise<{ deleted: string }> {
  return api<{ deleted: string }>(`/api/app/networks/${networkId}/`, {
    method: "DELETE",
  });
}

// ── Controllers ──
export function fetchControllers(): Promise<Controller[]> {
  return api<Controller[]>("/api/app/controllers/");
}
export function fetchControllerDetail(id: number): Promise<Controller> {
  return api<Controller>(`/api/app/controllers/${id}/`);
}
export function createController(data: { name: string; description?: string; uri: string; token: string }): Promise<Controller> {
  return api<Controller>("/api/app/controllers/", { method: "POST", body: JSON.stringify(data) });
}
export function updateController(id: number, data: { name?: string; description?: string; uri?: string; token?: string }): Promise<Controller> {
  return api<Controller>(`/api/app/controllers/${id}/`, { method: "PUT", body: JSON.stringify(data) });
}
export function deleteController(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/controllers/${id}/`, { method: "DELETE" });
}

// ── WebFilters ──
export function fetchWebfilters(): Promise<WebFilter[]> {
  return api<WebFilter[]>("/api/app/webfilters/");
}
export function fetchWebfiltersOrg(): Promise<WebFilterOrg[]> {
  return api<WebFilterOrg[]>("/api/app/webfilters-org/");
}
export function createWebfiltersOrg(data: { network_id: string }): Promise<WebFilterOrg> {
  return api<WebFilterOrg>("/api/app/webfilters-org/", { method: "POST", body: JSON.stringify(data) });
}
export function deleteWebfiltersOrg(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/webfilters-org/${id}/`, { method: "DELETE" });
}
export function fetchWebfilterDetail(id: number): Promise<WebFilter> {
  return api<WebFilter>(`/api/app/webfilters/${id}/`);
}
export function updateWebfilter(id: number, data: Partial<WebFilter>): Promise<WebFilter> {
  return api<WebFilter>(`/api/app/webfilters/${id}/`, { method: "PUT", body: JSON.stringify(data) });
}
export function deleteWebfilter(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/webfilters/${id}/`, { method: "DELETE" });
}
export function fetchWebfilterMembers(wfId: number): Promise<WebFilterMember[]> {
  return api<WebFilterMember[]>(`/api/app/webfilters/${wfId}/members/list/`);
}
export function addWebfilterMember(wfId: number, memberId: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/webfilters/${wfId}/members/`, { method: "POST", body: JSON.stringify({ member_id: memberId }) });
}
export function removeWebfilterMember(wfId: number, memberId: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/webfilters/${wfId}/members/${memberId}/`, { method: "DELETE" });
}

// ── Zabbix ──
export function fetchZabbixConfigs(): Promise<ZabbixConfig[]> {
  return api<ZabbixConfig[]>("/api/app/zabbix-configs/");
}
export function createZabbixConfig(data: { name: string; url: string; token: string }): Promise<ZabbixConfig> {
  return api<ZabbixConfig>("/api/app/zabbix-configs/", { method: "POST", body: JSON.stringify(data) });
}
export function updateZabbixConfig(id: number, data: Partial<ZabbixConfig>): Promise<ZabbixConfig> {
  return api<ZabbixConfig>(`/api/app/zabbix-configs/${id}/`, { method: "PUT", body: JSON.stringify(data) });
}
export function deleteZabbixConfig(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/zabbix-configs/${id}/`, { method: "DELETE" });
}

// ── Monitor ──
export function fetchMonitorRules(): Promise<MonitorRule[]> {
  return api<MonitorRule[]>("/api/app/monitor-rules/");
}
export function createMonitorRule(data: Partial<MonitorRule>): Promise<MonitorRule> {
  return api<MonitorRule>("/api/app/monitor-rules/", { method: "POST", body: JSON.stringify(data) });
}
export function updateMonitorRule(id: number, data: Partial<MonitorRule>): Promise<MonitorRule> {
  return api<MonitorRule>(`/api/app/monitor-rules/${id}/`, { method: "PUT", body: JSON.stringify(data) });
}
export function deleteMonitorRule(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/monitor-rules/${id}/`, { method: "DELETE" });
}
export function fetchMonitorItems(): Promise<MonitorItem[]> {
  return api<MonitorItem[]>("/api/app/monitor-items/");
}
export function createMonitorItem(data: { name: string; item_id: string }): Promise<MonitorItem> {
  return api<MonitorItem>("/api/app/monitor-items/", { method: "POST", body: JSON.stringify(data) });
}
export function updateMonitorItem(id: number, data: { name?: string; item_id?: string }): Promise<MonitorItem> {
  return api<MonitorItem>(`/api/app/monitor-items/${id}/`, { method: "PUT", body: JSON.stringify(data) });
}
export function deleteMonitorItem(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/monitor-items/${id}/`, { method: "DELETE" });
}
export function fetchMonitorHistory(): Promise<MonitorHistoryRow[]> {
  return api<MonitorHistoryRow[]>("/api/app/monitor-history/");
}

// ── Headscale ──
export function fetchHSUsers(): Promise<HSUser[]> {
  return api<HSUser[]>("/api/app/headscale-users/");
}
export function createHSUser(data: { name: string; description?: string; organization: number }): Promise<HSUser> {
  return api<HSUser>("/api/app/headscale-users/", { method: "POST", body: JSON.stringify(data) });
}
export function updateHSUser(id: number, data: Partial<HSUser>): Promise<HSUser> {
  return api<HSUser>(`/api/app/headscale-users/${id}/`, { method: "PUT", body: JSON.stringify(data) });
}
export function deleteHSUser(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/headscale-users/${id}/`, { method: "DELETE" });
}
export function fetchHSNodes(): Promise<HSNode[]> {
  return api<HSNode[]>("/api/app/headscale-nodes/");
}
export function fetchHSPreauthkeys(): Promise<HSPreauthkey[]> {
  return api<HSPreauthkey[]>("/api/app/headscale-preauthkeys/");
}
export function createHSPreauthkey(data: { hs_user_id: number; is_reusable?: boolean; is_ephemeral?: boolean }): Promise<HSPreauthkey> {
  return api<HSPreauthkey>("/api/app/headscale-preauthkeys/", { method: "POST", body: JSON.stringify(data) });
}
export function deleteHSPreauthkey(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/headscale-preauthkeys/${id}/`, { method: "DELETE" });
}

// ── Licenses ──
export function fetchLicenses(): Promise<LicenseItem[]> {
  return api<LicenseItem[]>("/api/app/licenses/");
}
export function uploadLicense(file: File): Promise<{ status: number; msg: string }> {
  const body = new FormData();
  body.append("file", file);
  return api<{ status: number; msg: string }>("/api/app/licenses/upload/", { method: "POST", body });
}
export function deleteLicense(id: number): Promise<{ deleted: number }> {
  return api<{ deleted: number }>(`/api/app/licenses/${id}/`, { method: "DELETE" });
}
/** `.lic` download — not JSON, so bypass `api()`. Returns the blob URL to click. */
export async function downloadLicense(id: number): Promise<string> {
  const backend = useBackendStore();
  if (!backend.selected) throw new Error("No backend selected");
  const base = backend.apiBase.replace(/\/$/, "");
  const res = await fetch(`${base}/api/app/licenses/download/${id}/`, { credentials: "include" });
  if (!res.ok) throw new ApiError(`API ${res.status} license download`, await res.json().catch(() => ({})));
  return URL.createObjectURL(await res.blob());
}

// -- OperationalTime --
export function fetchOperationalTimes(): Promise<OperationalTime[]> {
  return api<OperationalTime[]>("/api/app/operational-times/");
}
export function createOperationalTime(data: Partial<OperationalTime>): Promise<OperationalTime> {
  return api<OperationalTime>("/api/app/operational-times/", { method: "POST", body: JSON.stringify(data) });
}
export function updateOperationalTime(id: number, data: Partial<OperationalTime>): Promise<OperationalTime> {
  return api<OperationalTime>(`/api/app/operational-times/${id}/`, { method: "PUT", body: JSON.stringify(data) });
}
export function deleteOperationalTime(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/operational-times/${id}/`, { method: "DELETE" });
}

// -- Features (superuser) --
export function fetchFeatures(): Promise<Feature[]> {
  return api<Feature[]>("/api/app/features/");
}
export function createFeature(data: Partial<Feature>): Promise<Feature> {
  return api<Feature>("/api/app/features/", { method: "POST", body: JSON.stringify(data) });
}
export function updateFeature(id: number, data: Partial<Feature>): Promise<Feature> {
  return api<Feature>(`/api/app/features/${id}/`, { method: "PUT", body: JSON.stringify(data) });
}
export function deleteFeature(id: number): Promise<{ ok: boolean }> {
  return api<{ ok: boolean }>(`/api/app/features/${id}/`, { method: "DELETE" });
}

// -- Organizations + Devices (superuser) --
export function fetchOrganizationsDevices(): Promise<OrgWithDevices[]> {
  return api<OrgWithDevices[]>("/api/app/organizations/");
}

export function createOrganization(data: Record<string, unknown>): Promise<OrgWithDevices> {
  return api<OrgWithDevices>("/api/app/organizations/", { method: "POST", body: JSON.stringify(data) });
}
export function updateOrganization(id: number, data: Record<string, unknown>): Promise<OrgWithDevices> {
  return api<OrgWithDevices>(`/api/app/organizations/${id}/`, { method: "PATCH", body: JSON.stringify(data) });
}
export function deleteOrganization(id: number): Promise<{ deleted: number }> {
  return api<{ deleted: number }>(`/api/app/organizations/${id}/`, { method: "DELETE" });
}
/** `field` is one of logo / logo_dashboard / favicon; `null` clears it. */
export function setOrganizationImage(id: number, field: string, file: File | null): Promise<unknown> {
  if (!file) return api<unknown>(`/api/app/organizations/${id}/images/${field}/`, { method: "DELETE" });
  const body = new FormData();
  body.append("file", file);
  return api<unknown>(`/api/app/organizations/${id}/images/${field}/`, { method: "POST", body });
}

export function fetchGroupOrgs(): Promise<GroupOrg[]> {
  return api<GroupOrg[]>("/api/app/group-organizations/");
}
export function createGroupOrg(data: Record<string, unknown>): Promise<GroupOrg> {
  return api<GroupOrg>("/api/app/group-organizations/", { method: "POST", body: JSON.stringify(data) });
}
export function updateGroupOrg(id: number, data: Record<string, unknown>): Promise<GroupOrg> {
  return api<GroupOrg>(`/api/app/group-organizations/${id}/`, { method: "PATCH", body: JSON.stringify(data) });
}
export function deleteGroupOrg(id: number): Promise<{ deleted: number }> {
  return api<{ deleted: number }>(`/api/app/group-organizations/${id}/`, { method: "DELETE" });
}

export function fetchSites(): Promise<SiteItem[]> {
  return api<SiteItem[]>("/api/app/sites/");
}
export function createSite(data: { hostname: string; port: number; site_name: string }): Promise<SiteItem> {
  return api<SiteItem>("/api/app/sites/", { method: "POST", body: JSON.stringify(data) });
}

// -- Branding (unauthenticated, first fetch) --
export function fetchBranding(): Promise<Branding> {
  return api<Branding>("/api/app/branding/");
}

// -- Access history --
export function fetchAccessLogs(): Promise<AccessLogs> {
  return api<AccessLogs>("/api/app/access-logs/");
}

// SPEC V59/V172: paging and search both run server-side, so a row on page 40
// is found by typing its name.
export function fetchMqttRows(
  params: { page?: number; page_size?: number; q?: string } = {},
): Promise<MqttList> {
  const search = new URLSearchParams();
  if (params.page) search.set("page", String(params.page));
  if (params.page_size) search.set("page_size", String(params.page_size));
  const q = params.q?.trim();
  if (q) search.set("q", q);
  const qs = search.toString();
  return api<MqttList>(`/api/app/mqtt/${qs ? `?${qs}` : ""}`);
}

// ── Member writes (SPEC §C) ──
export function fetchControllerMembers(networkId: string): Promise<ControllerMemberOption[]> {
  return api<ControllerMemberOption[]>(
    `/api/app/networks/${networkId}/controller-members/`,
  );
}

function memberQuery(networkId?: string): string {
  return networkId ? `?network_id=${encodeURIComponent(networkId)}` : "";
}

export function fetchMemberDetail(memberId: string, networkId?: string): Promise<MemberWritable> {
  return api<MemberWritable>(
    `/api/app/members/${encodeURIComponent(memberId)}/${memberQuery(networkId)}`,
  );
}

export interface MemberCreateBody {
  network_id: string;
  member_id: string;
  name?: string;
  member_code?: string;
  description?: string;
  ipaddress?: string;
  tags?: string;
  is_authorized?: boolean;
  is_bridge?: boolean;
  is_no_auto_ip?: boolean;
  address?: string | null;
}

export function createMember(body: MemberCreateBody): Promise<MemberWritable> {
  return api<MemberWritable>("/api/app/members/", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateMember(
  memberId: string,
  body: Partial<Omit<MemberCreateBody, "network_id" | "member_id">>,
  networkId?: string,
): Promise<MemberWritable> {
  return api<MemberWritable>(
    `/api/app/members/${encodeURIComponent(memberId)}/${memberQuery(networkId)}`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export function deleteMember(
  memberId: string,
  force = false,
  networkId?: string,
): Promise<{ ok: boolean }> {
  const params = new URLSearchParams();
  if (force) params.set("force", "true");
  if (networkId) params.set("network_id", networkId);
  const qs = params.toString();
  return api<{ ok: boolean }>(
    `/api/app/members/${encodeURIComponent(memberId)}/${qs ? `?${qs}` : ""}`,
    { method: "DELETE" },
  );
}

/** Blur preview for the edit modal's Address field (V52: {lat, lng}, never POINT(...)). */
export function geocodeAddress(address: string): Promise<{ lat: number; lng: number }> {
  return api<{ lat: number; lng: number }>(
    `/api/app/geocode/?address=${encodeURIComponent(address)}`,
  );
}
