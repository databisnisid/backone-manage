// API types — mirror app/views.py response shapes (prepare_data + enrichment)

export interface Branding {
  title: string | null;
  logo_url: string | null;
  logo_dashboard_url: string | null;
  favicon_url: string | null;
}

export interface MeResponse {
  user: { id: number; username: string; name_or_email: string };
  organization: {
    uuid: string | null;
    name: string | null;
    is_no_org: boolean | null;
  };
  is_superuser: boolean;
  features: {
    is_2fa: boolean;
    is_mailauth_no_password: boolean;
    network_rules: boolean;
    /** V129: Monitor entitlement, superuser exempt. */
    is_nms: boolean;
    /** V130: Web Filters entitlement, superuser exempt. */
    webfilter: boolean;
  };
  permissions: MemberPermissions;
  /** SPEC V106-V113: server-computed network write capabilities. */
  networks: NetworkPermissions;
}

export interface NetworkPermissions {
  add: boolean;
  change: boolean;
  /** V116: network delete, denied to the operator like every other network write. */
  delete: boolean;
  routes_add: boolean;
  routes_delete: boolean;
  /** V111: the effective answer, never the raw org flag. */
  rules_edit: boolean;
  /** V114: the read side — the feature gate alone, so the operator keeps it. */
  rules_view: boolean;
  reasons: Record<
    "add" | "change" | "delete" | "routes_add" | "routes_delete" | "rules_edit",
    string | null
  >;
}

export interface MemberPermissions {
  members_add: boolean;
  members_change: boolean;
  members_delete: boolean;
  /** V124: `mqtt.view_mqtt`, the same permission the Wagtail menu requires. */
  mqtt_view: boolean;
  reasons: {
    add: string | null;
    change: string | null;
    delete: string | null;
  };
}

/** V147/V150: the list envelope, same shape for every caller. */
export interface MemberList {
  rows: Member[];
  total: number;
  page: number;
  page_size: number;
}

export interface Member {
  id: number;
  name: string;
  member_id: string;
  address: string | null;
  ipaddress: string | null;
  lat: number | null;
  lng: number | null;
  is_online: number;
  is_problem: number;
  problem_string: string;
  is_new: number;
  is_authorized: number;
  // V100: null when the controller record answers nothing usable (V102).
  quantum: { ready: boolean; version: string } | null;
  ssh_url?: string | null;
  web_url?: string | null;
  network_id: string;
  // V155: the network's name, beside its id.
  network_name: string;
  organization: string | null;
  mqtt?: MqttSummary | null;
}

export interface MqttSummary {
  cpu_usage: number | null;
  memory_usage: number | null;
  packet_loss: number | null;
  round_trip: number | null;
  uptime: number | null;
  rssi_signal: number | null;
  updated_at: string | null;
}

export interface MemberProblemInfo {
  problem: string | null;
  start_at: string | null;
  duration: number | null;
}

export interface MemberProblemHistory {
  problem: string | null;
  start_at: string | null;
  end_at: string | null;
  duration: number | null;
}

export interface MemberDetailInfo {
  member_id: string;
  name: string;
  member_code: string | null;
  description: string | null;
  address: string | null;
  location: string | null;
  ipaddress: string | null;
  is_online: number;
  is_authorized: number;
  is_bridge: boolean;
  is_no_auto_ip: boolean;
  is_dpi: boolean;
  is_waf: boolean;
  tags: string | null;
  mobile_number_first: string | null;
  online_at: string | null;
  offline_at: string | null;
  deauth_timer: number;
  deauth_timer_start: string | null;
  created_at: string | null;
  updated_at: string | null;
  organization: string | null;
  network: { network_id: string; name: string } | null;
  is_problem: number;
  is_new: number;
  lat: number | null;
  lng: number | null;
  quantum: { ready: boolean; version: string } | null;
  // V145: null when the viewer lacks the group/feature gate or the row is offline.
  ssh_url: string | null;
  web_url: string | null;
}

export interface TelemetryResponse {
  member: MemberDetailInfo;
  problems: MemberProblemInfo[];
  history: MemberProblemHistory[];
  mqtt: MqttDetail | null;
}

export interface MqttDetail extends MqttSummary {
  num_core: number;
  hostname: string | null;
  model: string | null;
  board_name: string | null;
  release_version: string | null;
  release_target: string | null;
  serialnumber: string | null;
  switchport_up: string | null;
  port_status: string | null;
  ipaddress_ts: string | null;
  is_rcall: boolean;
  is_waf: boolean;
  netify_uuid: string | null;
  quota_first: string | null;
  quota_first_raw: string | null;
  quota_first_current: number | null;
  quota_first_total: number | null;
  quota_first_day: number | null;
  quota_type: string | null;
  quota_prev: number | null;
  quota_prev_total: number | null;
  quota_prev_day: number | null;
  quota_prev_raw: string | null;
  quota_vnstat: string | null;
  rx_usage: number | null;
  tx_usage: number | null;
  total_usage: number | null;
  load_1: number | null;
  load_5: number | null;
  load_15: number | null;
  uptime_string: string | null;
  ipaddress: string | null;
  created_at: string | null;
  is_online: number;
}

export interface Network {
  network_id: string;
  name: string;
  description: string;
  /** V157: superuser-only — absent from the payload for every other user. */
  controller?: string;
  controller_uri?: string;
  ip_allocation: string;
  member_count: number;
  route_count: number;
  /** V180: stored column, never a controller probe. */
  is_public: boolean;
}

export interface Summary {
  members: number;
  online: number;
  offline: number;
  problems: number;
  networks: number;
}

export interface Problem {
  member: { member_id: string; name: string };
  problem: string | null;
  start_at: string | null;
  duration: number | null;
  is_done: boolean;
  network: string | null;
}

export interface Route {
  id: number;
  ip_network: string;
  gateway: string | null;
  gateway_member_name: string | null;
  network_id: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface NetworkDetail {
  network_id: string;
  name: string;
  description: string;
  ip_allocation: string;
  dns_domain: string;
  dns_servers: string;
  is_public: boolean;
  member_count: number;
  controller_name: string | null;
}

// One rule set per network (`NetworkRules` is OneToOne with `Networks`).
export interface NetworkRules {
  id: number;
  name: string;
  rules_definition: string;
  is_block_rule: boolean;
  mode: RuleMode;
  template_config: TemplateConfig;
  network_id: string;
}

export type RuleMode = "templated" | "custom";

// Mirrors networks/rules_template.py. `ports` rows are free-form; the named
// protocols carry fixed port constants the server owns (V62).
export interface TemplatePort {
  protocol: "tcp" | "udp";
  port: number;
}

export interface TemplateConfig {
  enabled?: boolean;
  layer2?: ("ipv4" | "arp" | "ipv6")[];
  protocols?: ("http" | "https" | "ssh" | "dns" | "ping")[];
  ports?: TemplatePort[];
  excluded_members?: string[];
}

export interface RuleCheatsheet {
  actions: string[];
  matches: { keyword: string; args: number; api: string | null }[];
  ethertypes: string[];
  ip_protocols: string[];
  clauses: string[];
}

export interface RuleValidation {
  ok: boolean;
  rules?: unknown[];
  count?: number;
  error?: string;
  line?: number | null;
  column?: number | null;
}


export interface Controller {
  id: number;
  name: string;
  description: string;
  uri: string;
  token: string;
  is_online: boolean;
  node_id: string;
  version: string;
}

export interface Feature {
  id: number;
  name: string;
  is_2fa: boolean;
  is_mailauth_no_password: boolean;
  is_webfilter: boolean;
  is_webfilter_multinet: boolean;
  is_headscale: boolean;
  is_zabbix: boolean;
}

export interface LicenseItem {
  id: number;
  node_id: string;
  organization_uuid: string | null;
  organization_name: string | null;
  /** `features_name` minus its trailing `/<org uuid>`; raw string stays in `license_features`. */
  features_name: string;
  license_features: string;
  valid: boolean;
  valid_until: string | null;
  /** The validator's own message (`VALID`, `EC1104`, …) — shown verbatim. */
  status_msg: string;
  is_block_rule: boolean;
  license_string: string;
  created_at: string | null;
}

export interface WebFilter {
  id: number;
  name: string;
  domains_black: string;
  domains_white: string;
  is_default_block: boolean;
  organization_uuid: string | null;
}

export interface WebFilterOrg {
  id: number;
  organization_id: number;
  organization_name: string;
  network_id: string;
  network_name: string;
  webfilter_names: string[];
}

export interface WebFilterMember {
  id: number;
  webfilter_id: number;
  member_id: number;
  member_name: string;
  member_member_id: string;
}

export interface ZabbixConfig {
  id: number;
  name: string;
  url: string;
  token: string;
}

export interface MonitorRule {
  id: number;
  name: string;
  item_id: string | null;
  item_name: string | null;
  item_threshold: number;
}

export interface MonitorItem {
  id: number;
  name: string;
  item_id: string;
}

export interface MonitorHistoryRow {
  id: number;
  member: { member_id: string | null; name: string | null };
  network: string | null;
  problem: string | null;
  start_at: string | null;
  end_at: string | null;
  duration: number | null;
}

export interface HSUser {
  id: number;
  name: string;
  description: string;
  created_at: string | null;
}

export interface HSNode {
  id: number;
  name: string;
  machine_key: string;
  node_key: string;
  addresses: string;
  created_at: string | null;
}

export interface HSPreauthkey {
  id: number;
  key: string;
  is_reusable: boolean;
  is_ephemeral: boolean;
  is_used: boolean;
  hs_user_id: number;
  expiration: string | null;
  created_at: string | null;
}

export interface OperationalTime {
  id: number;
  network_id: string;
  network_name: string | null;
  is_mon: boolean;
  is_tue: boolean;
  is_wed: boolean;
  is_thu: boolean;
  is_fri: boolean;
  is_sat: boolean;
  is_sun: boolean;
  mon_start: number;
  mon_end: number;
  tue_start: number;
  tue_end: number;
  wed_start: number;
  wed_end: number;
  thu_start: number;
  thu_end: number;
  fri_start: number;
  fri_end: number;
  sat_start: number;
  sat_end: number;
  sun_start: number;
  sun_end: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface Feature {
  id: number;
  name: string;
  description: string;
  uuid: string;
  number_of_network: number;
  number_of_member: number;
  network_multi_ip: boolean;
  network_rules: boolean;
  member_multi_ip: boolean;
  authorize: boolean;
  bridge: boolean;
  tags: boolean;
  web: boolean;
  ssh: boolean;
  synchronize: boolean;
  geolocation: boolean;
  online_offline: boolean;
  is_export: boolean;
  mobile_connect: boolean;
  map_dashboard: boolean;
  is_nms: boolean;
  is_webfilter: boolean;
  is_webfilter_multinet: boolean;
  is_dpi: boolean;
  is_telkomsel: boolean;
  is_deauth_timer: boolean;
  is_simple_list: boolean;
  is_lte_signal: boolean;
  created_at: string | null;
  updated_at: string | null;
}

export interface DeviceItem {
  id: number;
  name: string;
  device_id: string;
  username: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface OrgRef {
  id: number;
  name: string;
}

export interface OrgImage {
  id: number;
  url: string;
}

export interface SiteItem {
  id: number;
  hostname: string;
  port: number;
  site_name: string;
  is_default_site: boolean;
  bound_org: number | null;
}

export interface OrgWithDevices {
  id: number;
  name: string;
  uuid: string;
  is_no_org: boolean;
  controller: OrgRef | null;
  features: OrgRef | null;
  site: { id: number; hostname: string; port: number; site_name: string } | null;
  logo: OrgImage | null;
  logo_dashboard: OrgImage | null;
  favicon: OrgImage | null;
  devices: DeviceItem[];
}

export interface GroupOrg {
  id: number;
  name: string;
  main_org: OrgRef;
  member_org: OrgRef[];
}
export interface AccessLogItem {
  id: number;
  username: string | null;
  ip_address: string | null;
  user_agent: string | null;
  attempt_time: string | null;
  logout_time: string | null;
}

export interface AccessFailureItem {
  id: number;
  username: string | null;
  ip_address: string | null;
  user_agent: string | null;
  attempt_time: string | null;
  locked_out: boolean;
}

export interface AccessLogs {
  logs: AccessLogItem[];
  failures: AccessFailureItem[];
}

// ── Member writes (SPEC §C) ──
export interface MemberWritable {
  id: number;
  member_id: string;
  network_id: string;
  name: string;
  member_code: string | null;
  description: string | null;
  ipaddress: string | null;
  tags: string | null;
  is_authorized: number;
  is_bridge: boolean;
  is_no_auto_ip: boolean;
  address: string | null;
  lat: number | null;
  lng: number | null;
}

/** Controller member with no local row yet — the adopt picker's options. */
export interface ControllerMemberOption {
  member_id: string;
  authorized: boolean;
  ipaddress: string;
  /** V136: controller's `activeBridge`, so the Add modal can seed it. */
  is_bridge: boolean;
}

// -- MQTT telemetry list (SPEC §I, V59/V60) --
export interface MqttList {
  rows: MqttTelemetryRow[];
  total: number;
  page: number;
  page_size: number;
}

export interface MqttTelemetryRow {
  member_id: string;
  /** Disambiguates a member id shared across networks (V183); null when ambiguous. */
  network_id: string | null;
  name: string | null;
  hostname: string | null;
  ipaddress: string | null;
  release_version: string | null;
  uptime: string;
  updated_at: string | null;
  /** Freshness of the stored snapshot, never member presence (V60). */
  is_fresh: boolean;
}
