<template>
  <UDashboardPanel id="member-detail">
    <template #header>
      <UDashboardNavbar :title="data?.member?.name || 'Member'">
        <template #leading>
          <UDashboardSidebarCollapse />
        </template>
        <template #trailing>
          <UButton
            v-if="canChange"
            icon="i-lucide-pencil"
            label="Edit"
            variant="ghost"
            @click="openEdit"
          />
          <UButton
            v-if="canDelete"
            icon="i-lucide-trash-2"
            label="Delete"
            color="error"
            variant="ghost"
            @click="remove"
          />
        </template>
      </UDashboardNavbar>
    </template>

    <template #body>
      <div v-if="data" class="grid gap-4 p-4">

        <!-- V144: status and security live as badges here, not as rows. -->
        <div class="flex flex-wrap items-center gap-2">
          <UBadge
            :color="data.member.is_online ? 'success' : 'neutral'"
            variant="subtle"
            size="md"
          >
            <template #leading>
              <span :class="['size-2 rounded-full', data.member.is_online ? 'bg-emerald-500' : 'bg-gray-400']" />
            </template>
            {{ onlineLabel }}
          </UBadge>
          <UBadge
            v-if="data.member.quantum"
            :color="data.member.quantum.ready ? 'success' : 'neutral'"
            variant="subtle"
            size="md"
            :title="`BackOne ${data.member.quantum.version}`"
          >
            <template #leading>
              <UIcon
                :name="data.member.quantum.ready ? 'i-lucide-atom' : 'i-lucide-lock'"
                class="size-3.5"
              />
            </template>
            {{ data.member.quantum.ready ? "Quantum Ready" : "Classic" }}
          </UBadge>
          <UBadge
            v-if="data.member.is_problem"
            color="error"
            variant="subtle"
            size="md"
          >
            <template #leading>
              <UIcon name="i-lucide-alert-triangle" class="size-3.5" />
            </template>
            {{ problemLabel }}
          </UBadge>
          <!-- V145: same gate as the list; a null URL hides the button. -->
          <UTooltip v-if="data.member.ssh_url" text="Remote SSH">
            <UButton
              :to="data.member.ssh_url"
              target="_blank"
              rel="noreferrer"
              icon="i-lucide-terminal"
              size="sm"
              color="neutral"
              variant="outline"
              aria-label="Remote SSH"
            />
          </UTooltip>
          <UTooltip v-if="data.member.web_url" text="Remote web">
            <UButton
              :to="data.member.web_url"
              target="_blank"
              rel="noreferrer"
              icon="i-lucide-globe"
              size="sm"
              color="neutral"
              variant="outline"
              aria-label="Remote web"
            />
          </UTooltip>
        </div>

        <div class="grid gap-4 lg:grid-cols-2">
          <!-- Overview -->
          <div class="rounded-lg border border-default bg-(--ui-bg) p-5 shadow-sm">
            <h2 class="text-sm font-medium text-(--ui-text-dimmed)">Overview</h2>
            <dl class="mt-3 grid grid-cols-2 gap-4 text-sm">
              <div>
                <dt class="text-(--ui-text-dimmed)">Member ID</dt>
                <dd class="mt-0.5 font-mono text-xs">{{ data.member.member_id }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">IP</dt>
                <dd class="mt-0.5 font-mono text-xs">{{ displayIp }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Network</dt>
                <dd class="mt-0.5 font-mono text-xs">{{ data.member.network?.name || data.member.network?.network_id || "—" }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Location</dt>
                <dd class="mt-0.5">{{ data.member.location || "—" }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Address</dt>
                <dd class="mt-0.5">{{ data.member.address || "—" }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Organization</dt>
                <dd class="mt-0.5">{{ data.member.organization || "—" }}</dd>
              </div>
            </dl>

            <!-- Timeline merged into Overview -->
            <dl class="mt-3 grid grid-cols-2 gap-4 text-sm">
              <div>
                <dt class="text-(--ui-text-dimmed)">First seen</dt>
                <dd class="mt-0.5" :title="fmtDateTime(data.member.created_at)">
                  {{ fmtRelative(data.member.created_at, now) }}
                </dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Last update</dt>
                <dd class="mt-0.5" :title="fmtDateTime(data.member.updated_at)">
                  {{ fmtRelative(data.member.updated_at, now) }}
                </dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Online since</dt>
                <dd class="mt-0.5">{{ fmtDateTime(data.member.online_at) }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Offline since</dt>
                <dd class="mt-0.5">{{ fmtDateTime(data.member.offline_at) }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Member code</dt>
                <dd class="mt-0.5 font-mono text-xs">{{ data.member.member_code || "—" }}</dd>
              </div>
            </dl>
          </div>

          <!-- Location map (right of Overview, compact) -->
          <div class="flex flex-col rounded-lg border border-default bg-(--ui-bg) p-5 shadow-sm lg:h-full">
            <h2 class="text-sm font-medium text-(--ui-text-dimmed)">Location</h2>
            <div v-if="data.member.lat != null && data.member.lng != null" class="mt-3 lg:flex-1">
              <MapPanel
                :lat="data.member.lat"
                :lng="data.member.lng"
                height="h-[300px] lg:h-full"
                :zoom="15"
                single
              />
            </div>
            <div v-else class="mt-3 flex-1 text-sm text-(--ui-text-dimmed)">
              No location data.
            </div>
          </div>
        </div>

        <div class="grid gap-4 lg:grid-cols-2">
          <!-- System -->
          <div v-if="data.mqtt" class="rounded-lg border border-default bg-(--ui-bg) p-5 shadow-sm">
            <h2 class="text-sm font-medium text-(--ui-text-dimmed)">System</h2>
            <dl class="mt-3 grid grid-cols-2 gap-4 text-sm">
              <div>
                <dt class="text-(--ui-text-dimmed)">Hostname</dt>
                <dd class="mt-0.5 font-mono text-xs">{{ data.mqtt.hostname || "—" }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Model</dt>
                <dd class="mt-0.5 text-xs">{{ data.mqtt.model || "—" }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Board</dt>
                <dd class="mt-0.5 text-xs">{{ data.mqtt.board_name || "—" }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Firmware</dt>
                <dd class="mt-0.5 font-mono text-xs">{{ data.mqtt.release_version || "—" }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Target</dt>
                <dd class="mt-0.5 font-mono text-xs">{{ data.mqtt.release_target || "—" }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Serial</dt>
                <dd class="mt-0.5 font-mono text-xs">{{ data.mqtt.serialnumber || "—" }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Uptime</dt>
                <dd class="mt-0.5">{{ data.mqtt.uptime_string || fmtSeconds(data.mqtt.uptime || 0) || "—" }}</dd>
              </div>
            </dl>
            <div class="mt-4 space-y-1.5 border-t border-default pt-3 text-xs">
              <div class="flex items-center justify-between">
                <span class="text-(--ui-text-dimmed)">RCALL</span>
                <span :class="data.mqtt.is_rcall ? 'text-emerald-600' : 'text-(--ui-text-dimmed)'">{{ data.mqtt.is_rcall ? "running" : "off" }}</span>
              </div>
              <div class="flex items-center justify-between">
                <span class="text-(--ui-text-dimmed)">WAF</span>
                <span :class="data.mqtt.is_waf ? 'text-emerald-600' : 'text-(--ui-text-dimmed)'">{{ data.mqtt.is_waf ? "enabled" : "off" }}</span>
              </div>
              <div class="flex items-center justify-between">
                <span class="text-(--ui-text-dimmed)">Netify UUID</span>
                <span class="font-mono">{{ data.mqtt.netify_uuid || "—" }}</span>
              </div>
              <div class="flex items-center justify-between">
                <span class="text-(--ui-text-dimmed)">Tailscale IP</span>
                <span class="font-mono">{{ data.mqtt.ipaddress_ts || "—" }}</span>
              </div>
            </div>
          </div>


        <!-- Config -->
        <div v-if="data.member" class="rounded-lg border border-default bg-(--ui-bg) p-5 shadow-sm">
          <h2 class="text-sm font-medium text-(--ui-text-dimmed)">Configuration</h2>
          <dl class="mt-3 grid grid-cols-2 gap-4 text-sm">
            <div>
              <dt class="text-(--ui-text-dimmed)">Authorized</dt>
              <dd class="mt-0.5">
                <span :class="data.member.is_authorized ? 'text-emerald-600' : 'text-red-600'">{{ data.member.is_authorized ? "yes" : "no" }}</span>
              </dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">Bridge</dt>
              <dd class="mt-0.5">{{ data.member.is_bridge ? "yes" : "no" }}</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">No auto IP</dt>
              <dd class="mt-0.5">{{ data.member.is_no_auto_ip ? "yes" : "no" }}</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">DPI</dt>
              <dd class="mt-0.5">{{ data.member.is_dpi ? "enabled" : "off" }}</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">WAF</dt>
              <dd class="mt-0.5">{{ data.member.is_waf ? "enabled" : "off" }}</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">Tags</dt>
              <dd class="mt-0.5 font-mono text-xs">{{ data.member.tags || "—" }}</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">Mobile</dt>
              <dd class="mt-0.5 font-mono text-xs">{{ data.member.mobile_number_first || "—" }}</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">Deauth timer</dt>
              <dd class="mt-0.5">{{ data.member.deauth_timer ? data.member.deauth_timer + " h" : "—" }}</dd>
            </div>
          </dl>
        </div>
        </div>

        <!-- Quota -->
        <div class="rounded-lg border border-default bg-(--ui-bg) p-5 shadow-sm">
          <h2 class="text-sm font-medium text-(--ui-text-dimmed)">Quota</h2>
          <div v-if="data.mqtt" class="mt-3">
            <div class="mb-1 flex justify-between text-sm">
              <span class="text-(--ui-text)">{{ quotaPct }}% used</span>
              <span class="text-(--ui-text-dimmed)">
                {{ fmtBytes(data.mqtt.quota_first_current ?? 0) }} / {{ fmtBytes(data.mqtt.quota_first_total ?? 0) }}
              </span>
            </div>
            <div class="h-2 w-full overflow-hidden rounded-full bg-(--ui-bg-elevated)">
              <div
                :class="['h-full rounded-full', quotaPct > 90 ? 'bg-red-500' : quotaPct > 70 ? 'bg-amber-500' : 'bg-emerald-500']"
                :style="{ width: quotaPct + '%' }"
              />
            </div>
            <dl class="mt-4 grid grid-cols-2 gap-x-4 gap-y-2 text-sm md:grid-cols-4">
              <div>
                <dt class="text-(--ui-text-dimmed)">Used today</dt>
                <dd class="mt-0.5">{{ fmtBytes(data.mqtt.quota_first_day ?? 0) }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Yesterday</dt>
                <dd class="mt-0.5">{{ fmtBytes(data.mqtt.quota_prev ?? 0) }} / {{ fmtBytes(data.mqtt.quota_prev_total ?? 0) }}</dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">RX/TX (vnstat)</dt>
                <dd class="mt-0.5 font-mono text-xs">
                  {{ data.mqtt.rx_usage != null ? fmtBytes(data.mqtt.rx_usage) : "—" }} / {{ data.mqtt.tx_usage != null ? fmtBytes(data.mqtt.tx_usage) : "—" }}
                </dd>
              </div>
              <div>
                <dt class="text-(--ui-text-dimmed)">Total (vnstat)</dt>
                <dd class="mt-0.5 font-mono text-xs">{{ data.mqtt.total_usage != null ? fmtBytes(data.mqtt.total_usage) : "—" }}</dd>
              </div>
            </dl>
          </div>
          <div v-else class="mt-3 text-sm text-(--ui-text-dimmed)">No quota data.</div>
        </div>

        <!-- Telemetry -->
        <div class="rounded-lg border border-default bg-(--ui-bg) p-5 shadow-sm">
          <h2 class="text-sm font-medium text-(--ui-text-dimmed)">Telemetry</h2>
          <div v-if="data.mqtt" class="mt-3 grid gap-6 md:grid-cols-2">
            <figure class="m-0">
              <div ref="chartEl" class="h-48 w-full"></div>
              <figcaption class="text-center text-sm font-medium">CPU {{ cpuPct }}%</figcaption>
            </figure>
            <figure class="m-0">
              <div ref="memChartEl" class="h-48 w-full"></div>
              <figcaption class="text-center text-sm font-medium">Memory {{ memPct }}%</figcaption>
            </figure>
          </div>
          <dl v-if="data.mqtt" class="mt-4 grid grid-cols-2 gap-4 text-sm md:grid-cols-4">
            <div>
              <dt class="text-(--ui-text-dimmed)">RSSI</dt>
              <dd class="mt-0.5">{{ data.mqtt.rssi_signal ?? "—" }} dBm</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">Cores</dt>
              <dd class="mt-0.5">{{ data.mqtt.num_core ?? "—" }}</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">Packet loss</dt>
              <dd class="mt-0.5">
                <span :class="lossClass">{{ data.mqtt.packet_loss != null && data.mqtt.packet_loss >= 0 ? data.mqtt.packet_loss + "%" : "—" }}</span>
              </dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">RTT</dt>
              <dd class="mt-0.5">{{ data.mqtt.round_trip != null && data.mqtt.round_trip >= 0 ? data.mqtt.round_trip + " ms" : "—" }}</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">Switch port up</dt>
              <dd class="mt-0.5 font-mono text-xs">{{ data.mqtt.switchport_up || "—" }}</dd>
            </div>
            <div>
              <dt class="text-(--ui-text-dimmed)">Port status</dt>
              <dd class="mt-0.5 font-mono text-xs">{{ data.mqtt.port_status || "—" }}</dd>
            </div>
            <div class="col-span-2 md:col-span-4">
              <dt class="text-(--ui-text-dimmed)">Load 1 / 5 / 15</dt>
              <dd class="mt-0.5 font-mono text-xs">{{ data.mqtt.load_1 }} / {{ data.mqtt.load_5 }} / {{ data.mqtt.load_15 }}</dd>
            </div>
            <div class="col-span-2 md:col-span-4">
              <dt class="text-(--ui-text-dimmed)">Last update</dt>
              <dd class="mt-0.5" :title="fmtDateTime(data.mqtt.updated_at)">{{ fmtRelative(data.mqtt.updated_at, now) }}</dd>
            </div>
          </dl>
          <div v-else class="mt-3 text-sm text-(--ui-text-dimmed)">No telemetry for this member.</div>
        </div>


        <!-- Problems -->
        <div
          v-if="data.problems.length || data.history?.length"
          class="rounded-lg border border-default bg-(--ui-bg) p-5 shadow-sm"
        >
          <template v-if="data.problems.length">
            <h2 class="text-sm font-medium text-(--ui-text-dimmed)">Open problems</h2>
            <ul class="mt-3 space-y-2">
              <li
                v-for="(p, i) in data.problems"
                :key="i"
                class="flex items-center justify-between gap-2 rounded-lg border border-red-700/40 bg-red-500/10 px-3 py-2 text-sm"
              >
                <span class="text-red-600">{{ p.problem }}</span>
                <span class="shrink-0 text-xs text-(--ui-text-dimmed)">
                  {{ p.start_at ? p.start_at.replace("T", " ").slice(0, 16) : "—" }}
                  <template v-if="p.duration"> · {{ fmtSeconds(p.duration) }}</template>
                </span>
              </li>
            </ul>
          </template>
          <template v-if="data.history?.length">
            <h2 class="text-sm font-medium text-(--ui-text-dimmed)" :class="{ 'mt-4': data.problems.length }">
              Problem history
            </h2>
            <ul class="mt-3 space-y-2">
              <li
                v-for="(p, i) in data.history"
                :key="`h${i}`"
                class="flex items-center justify-between gap-2 rounded-lg border border-default bg-(--ui-bg-elevated) px-3 py-2 text-sm"
              >
                <span>{{ p.problem }}</span>
                <span class="shrink-0 text-xs text-(--ui-text-dimmed)" :title="`${fmtDateTime(p.start_at)} → ${fmtDateTime(p.end_at)}`">
                  {{ p.end_at ? fmtRelative(p.end_at, now) : "—" }}
                  <template v-if="p.duration"> · {{ fmtSeconds(p.duration) }}</template>
                </span>
              </li>
            </ul>
          </template>
        </div>
      </div>
      <div v-else class="p-4 text-sm text-(--ui-text-dimmed)">Loading…</div>

      <UModal v-model:open="modalOpen" title="Edit Member">
        <template #body>
          <UForm :state="form" @submit="submit">
            <UFormField label="Name" name="name" required>
              <UInput v-model="form.name" />
            </UFormField>
            <UFormField label="Member Code" name="member_code">
              <UInput v-model="form.member_code" />
            </UFormField>
            <UFormField label="IP Address" name="ipaddress">
              <UInput v-model="form.ipaddress" placeholder="Comma-separated; must be inside the network CIDR" />
            </UFormField>
            <UFormField label="Tags" name="tags">
              <UInput v-model="form.tags" />
            </UFormField>
            <UFormField label="Description" name="description">
              <UTextarea v-model="form.description" />
            </UFormField>
            <UFormField label="Address" name="address">
              <UInput v-model="form.address" placeholder="Resolved to a map point on save" @blur="resolveAddress" @keydown.enter="addressEnter" />
            </UFormField>
            <div class="mt-2 overflow-hidden rounded-lg border border-default">
              <MapPanel :lat="preview.lat" :lng="preview.lng" height="h-44" :zoom="15" single />
            </div>
            <p v-if="geocodeHint" class="mt-1 text-xs text-red-600">{{ geocodeHint }}</p>
            <div class="mt-2 grid gap-2">
              <UCheckbox v-model="form.is_authorized" label="Authorized" />
              <UCheckbox v-model="form.is_bridge" label="Bridge mode" />
              <UCheckbox v-model="form.is_no_auto_ip" label="No auto assign IP" />
            </div>
            <p class="mt-2 text-xs text-(--ui-text-dimmed)">
              Member ID and network are immutable; re-adopt on another network instead.
            </p>
            <div v-if="error" class="mt-2 p-2 rounded bg-red-50 text-red-700 text-sm dark:bg-red-900/20 dark:text-red-400">{{ error }}</div>
            <div class="flex justify-end gap-2 pt-4">
              <UButton variant="outline" @click="modalOpen = false">Cancel</UButton>
              <UButton type="submit" :loading="saving">Save</UButton>
            </div>
          </UForm>
        </template>
      </UModal>
    </template>
  </UDashboardPanel>
</template>

<script setup lang="ts">
import type { TelemetryResponse } from "~/types/api";
import { fmtDateTime, fmtRelative } from "~/utils/format";

const data = ref<TelemetryResponse | null>(null);
/** V73: ticking clock so relative labels advance without a reload. */
const now = useNow();
const route = useRoute();
const auth = useAuthStore();
await requireAuth();
if (auth.loggedIn) {
  try {
    data.value = await api<TelemetryResponse>(
      `/api/app/members/${encodeURIComponent(route.params.memberId as string)}/telemetry/`,
    );
  } catch {
    data.value = null;
  }
}

// V143/V144: one status surface — the poller writes the badge fields onto the
// object the template already reads, so the badges, the title and the problem
// list agree without a reload.
usePolledMembers(
  (rows) => {
    const row = rows.find(
      (r) => r.member_id === route.params.memberId,
    );
    if (row && data.value) {
      data.value.member.is_online = row.is_online;
      data.value.member.quantum = row.quantum;
      data.value.member.is_problem = row.is_problem;
      // V145: the URLs follow `is_online`, so a tick retires a dead button.
      data.value.member.ssh_url = row.ssh_url ?? null;
      data.value.member.web_url = row.web_url ?? null;
    }
  },
  () => saving.value,
);

// Capability from the server (§C); the write views re-check regardless.
const canChange = computed(() => auth.me?.permissions?.members_change === true);
const canDelete = computed(() => auth.me?.permissions?.members_delete === true);

const modalOpen = ref(false);
const saving = ref(false);
const error = ref("");
const form = reactive({
  name: "",
  member_code: "",
  description: "",
  ipaddress: "",
  tags: "",
  address: "",
  is_authorized: false,
  is_bridge: false,
  is_no_auto_ip: false,
});
// Resolved point for the read-only preview; never sent back to the server.
const geocodeHint = ref("");
/** Blur preview only (V50): the server still resolves `address` on save.
 *  Token drops out-of-order answers when the user blurs again mid-flight. */
let geocodeToken = 0;
async function resolveAddress() {
  const address = form.address.trim();
  const token = ++geocodeToken;
  geocodeHint.value = "";
  if (!address) {
    preview.value = { lat: null, lng: null };
    return;
  }
  try {
    const loc = await geocodeAddress(address);
    if (token !== geocodeToken) return;
    preview.value = { lat: loc.lat, lng: loc.lng };
  } catch (e: any) {
    if (token !== geocodeToken) return;
    preview.value = { lat: null, lng: null };
    geocodeHint.value = ruleMessage(e?.data || e) || "Address not found";
  }
}

/** Enter previews like blur (V53) without submitting the form. Bail on IME
 *  composition first (V54): cancelling the candidate-confirming Enter breaks
 *  typing, and `form.address` still holds the pre-composition text. */
function addressEnter(e: KeyboardEvent) {
  if (e.isComposing || e.keyCode === 229) return;
  e.preventDefault();
  resolveAddress();
}
const preview = ref<{ lat: number | null; lng: number | null }>({ lat: null, lng: null });

async function openEdit() {
  if (!data.value) return;
  error.value = "";
  geocodeHint.value = "";
  // The list/telemetry payload is informational; the edit form loads the row
  // itself so a stale page can never PATCH over a newer value (§C).
  const row = await fetchMemberDetail(data.value.member.member_id);
  form.name = row.name;
  form.member_code = row.member_code || "";
  form.description = row.description || "";
  form.ipaddress = row.ipaddress || "";
  form.tags = row.tags || "";
  form.is_authorized = !!row.is_authorized;
  form.is_bridge = row.is_bridge;
  form.is_no_auto_ip = row.is_no_auto_ip;
  form.address = row.address || "";
  preview.value = { lat: row.lat, lng: row.lng };
  modalOpen.value = true;
}

function ruleMessage(data: any): string {
  const rule = data?.rule;
  if (rule === "superuser_no_member_write") {
    return "A superuser cannot write members (platform operator, not tenant).";
  }
  if (rule && rule !== "perm_missing") return `Denied: ${rule}`;
  if (typeof data?.error === "string") return data.error;
  if (data?.error && typeof data.error === "object") {
    return Object.values(data.error).flat().join(" ") || "Request failed";
  }
  return "Request failed";
}

async function submit() {
  if (!data.value) return;
  saving.value = true;
  error.value = "";
  try {
    const row = await updateMember(data.value.member.member_id, { ...form });
    modalOpen.value = false;
    data.value.member.name = row.name;
    data.value.member.member_code = row.member_code;
    data.value.member.description = row.description;
    data.value.member.ipaddress = row.ipaddress;
    data.value.member.tags = row.tags;
    data.value.member.is_authorized = row.is_authorized;
    data.value.member.is_bridge = row.is_bridge;
    data.value.member.is_no_auto_ip = row.is_no_auto_ip;
    data.value.member.address = row.address;
    data.value.member.lat = row.lat;
    data.value.member.lng = row.lng;
    preview.value = { lat: row.lat, lng: row.lng };
  } catch (e: any) {
    error.value = ruleMessage(e?.data || e);
  } finally {
    saving.value = false;
  }
}

async function remove() {
  if (!data.value) return;
  const id = data.value.member.member_id;
  if (!confirm(`Delete member "${data.value.member.name}"? This removes it from the controller too.`)) {
    return;
  }
  try {
    await deleteMember(id);
  } catch (e: any) {
    const body = e?.data;
    if (body?.rule === "controller_refused_delete") {
      // §V42: the controller no longer has this member, so the row can only be
      // dropped locally — and only after the caller sees the refusal.
      const refusal = typeof body.error === "string" ? body.error : "controller refused delete";
      if (!confirm(`${refusal}\n\nDrop the local row anyway (leaves the controller alone)?`)) {
        return;
      }
      await deleteMember(id, true);
    } else {
      alert(ruleMessage(body || e));
      return;
    }
  }
  navigateTo("/members");
}

const chartEl = ref<HTMLElement | null>(null);
const memChartEl = ref<HTMLElement | null>(null);
const cpuChart = useECharts(chartEl);
const memChart = useECharts(memChartEl);

function fmtSeconds(s: number): string {
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.round(s / 60)}m`;
  if (s < 86400) return `${Math.round(s / 3600)}h`;
  return `${Math.round(s / 86400)}d`;
}

function fmtBytes(n: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let u = 0;
  while (v >= 1024 && u < units.length - 1) {
    v /= 1024;
    u++;
  }
  return `${v.toFixed(v >= 100 || u === 0 ? 0 : 1)} ${units[u]}`;
}

const onlineLabel = computed(() =>
  data.value?.member.is_online ? "Online" : "Offline",
);
// V144: the badge says which problem is open, not just that one is.
const problemLabel = computed(
  () => data.value?.problems?.[0]?.problem || "Open problem",
);
const displayIp = computed(
  () => data.value?.mqtt?.ipaddress || data.value?.member.ipaddress || "—",
);
const quotaPct = computed(() => {
  const m = data.value?.mqtt;
  if (!m || !m.quota_first_total) return 0;
  const cur = m.quota_first_current ?? 0;
  return Math.min(100, Math.round((cur / m.quota_first_total) * 100));
});

// Both fields are percentages straight from the device payload.
function asPct(v: number | null | undefined): number {
  return v == null || !Number.isFinite(v) ? 0 : Math.min(100, Math.max(0, Math.round(v)));
}
const cpuPct = computed(() => asPct(data.value?.mqtt?.cpu_usage));
const memPct = computed(() => asPct(data.value?.mqtt?.memory_usage));
const lossClass = computed(() => {
  const loss = data.value?.mqtt?.packet_loss;
  if (loss == null || loss < 0) return "";
  return loss > 5 ? "text-red-600" : loss > 1 ? "text-amber-600" : "text-emerald-600";
});
function donut(pct: number, name: string, color: string) {
  // V91: canvas cannot inherit CSS vars, so the palette is chosen in JS.
  const dark = colorMode.value === "dark";
  return {
    tooltip: { trigger: "item", formatter: "{b}: {c}%" },
    series: [
      {
        type: "pie",
        radius: ["58%", "80%"],
        avoidLabelOverlap: false,
        label: { show: false },
        data: [
          { value: pct, name: `${name} used`, itemStyle: { color } },
          { value: 100 - pct, name: "Free", itemStyle: { color: dark ? "#3f3f46" : "#e2e8f0" } },
        ],
      },
    ],
  };
}

const colorMode = useColorMode();

function drawDonuts() {
  if (chartEl.value) cpuChart.setOption(donut(cpuPct.value, "CPU", "#0ea5e9"));
  if (memChartEl.value) memChart.setOption(donut(memPct.value, "Memory", "#8b5cf6"));
}

// Data is loaded during setup (top-level await), so the template is already
// rendered by onMounted — a watcher would fire before the refs exist.
onMounted(async () => {
  await nextTick();
  if (!data.value?.mqtt) return;
  drawDonuts();
});

watch(() => colorMode.value, drawDonuts);

onUnmounted(() => {
  cpuChart.dispose();
  memChart.dispose();
});
</script>