<template>
  <UDashboardPanel id="mqtt">
    <template #header>
      <UDashboardNavbar title="MQTT Telemetry">
        <template #leading>
          <UDashboardSidebarCollapse />
        </template>
      </UDashboardNavbar>
    </template>

    <template #body>
      <div class="space-y-4 p-4">
        <UInput
          v-model="search"
          icon="i-lucide-search"
          placeholder="Search by name, member ID, hostname or IP…"
          class="max-w-sm"
        />
        <p class="text-xs text-(--ui-text-dimmed)">
          Showing {{ visible.length }} of {{ rows.length }} snapshots
        </p>
        <div class="overflow-hidden rounded-lg border border-default bg-(--ui-bg) shadow-sm">
          <table class="w-full text-sm">
            <thead>
              <tr class="border-b border-default bg-(--ui-bg-elevated) text-left text-(--ui-text-dimmed)">
                <th class="px-4 py-3 font-medium">Member</th>
                <th class="px-4 py-3 font-medium">Member ID</th>
                <th class="px-4 py-3 font-medium">Hostname</th>
                <th class="px-4 py-3 font-medium">IP</th>
                <th class="px-4 py-3 font-medium">Release</th>
                <th class="px-4 py-3 font-medium">Uptime</th>
                <th class="px-4 py-3 font-medium">Snapshot</th>
                <th class="px-4 py-3 font-medium">Updated</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in visible"
                :key="r.member_id"
                class="cursor-pointer border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
                @click="navigateToMember(r.member_id)"
              >
                <td class="px-4 py-3 font-medium">
                  <span v-if="r.name">{{ r.name }}</span>
                  <span v-else class="text-(--ui-text-dimmed)">—</span>
                </td>
                <td class="px-4 py-3 font-mono text-xs text-(--ui-text-dimmed)">{{ r.member_id }}</td>
                <td class="px-4 py-3 text-xs">{{ r.hostname || "—" }}</td>
                <td class="px-4 py-3 font-mono text-xs text-(--ui-text-dimmed)">{{ r.ipaddress || "—" }}</td>
                <td class="px-4 py-3 text-xs text-(--ui-text-dimmed)">{{ r.release_version || "—" }}</td>
                <td class="max-w-xs truncate px-4 py-3 text-xs text-(--ui-text-dimmed)" :title="r.uptime">
                  {{ r.uptime || "—" }}
                </td>
                <td class="px-4 py-3">
                  <UBadge
                    :color="r.is_fresh ? 'success' : 'warning'"
                    variant="subtle"
                    size="sm"
                  >
                    {{ r.is_fresh ? "fresh" : "stale" }}
                  </UBadge>
                </td>
                <td class="px-4 py-3 text-xs text-(--ui-text-dimmed)" :title="fmt(r.updated_at)">
                  {{ fmtRelative(r.updated_at) }}
                </td>
              </tr>
              <tr v-if="!visible.length">
                <td colspan="8" class="px-4 py-6 text-center text-(--ui-text-dimmed)">No telemetry</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>
  </UDashboardPanel>
</template>

<script setup lang="ts">
import type { MqttTelemetryRow } from "~/types/api";

const search = ref("");
const rows = ref<MqttTelemetryRow[]>([]);

const auth = useAuthStore();
await requireAuth();
if (auth.loggedIn) {
  rows.value = await fetchMqttRows();
}

// V59: the backend caps and sorts; the page only filters what it received.
const visible = computed<MqttTelemetryRow[]>(() => {
  const q = search.value.trim().toLowerCase();
  if (!q) return rows.value;
  return rows.value.filter(
    (r) =>
      r.name?.toLowerCase().includes(q) ||
      r.member_id.toLowerCase().includes(q) ||
      r.hostname?.toLowerCase().includes(q) ||
      r.ipaddress?.toLowerCase().includes(q),
  );
});

const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 31536000],
  ["month", 2592000],
  ["day", 86400],
  ["hour", 3600],
  ["minute", 60],
];

function fmt(value: string | null) {
  return value ? new Date(value).toLocaleString() : "—";
}

function fmtRelative(value: string | null) {
  if (!value) return "—";
  const seconds = Math.round((new Date(value).getTime() - Date.now()) / 1000);
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return rtf.format(Math.round(seconds / size), unit);
  }
  return rtf.format(seconds, "second");
}

function navigateToMember(id: string) {
  navigateTo(`/members/${encodeURIComponent(id)}`);
}
</script>
