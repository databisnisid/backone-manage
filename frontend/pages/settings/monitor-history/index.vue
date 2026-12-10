<template>
  <div v-if="enabled" class="space-y-4">
    <div class="flex items-center justify-between">
      <h2 class="text-lg font-semibold">Monitor History</h2>
      <UInput v-model="search" icon="i-lucide-search" placeholder="Search member, problem, network" class="w-72" />
    </div>
    <div class="overflow-hidden rounded-lg border border-default bg-(--ui-bg) shadow-sm">
      <table class="w-full text-sm">
        <thead>
          <tr class="border-b border-default bg-(--ui-bg-elevated) text-left text-(--ui-text-dimmed)">
            <th class="px-4 py-3 font-medium">Member</th>
            <th class="px-4 py-3 font-medium">Problem</th>
            <th class="px-4 py-3 font-medium">Network</th>
            <th class="px-4 py-3 font-medium">Start</th>
            <th class="px-4 py-3 font-medium">End</th>
            <th class="px-4 py-3 font-medium">Duration</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="(p, i) in filtered"
            :key="`${p.id}-${i}`"
            class="border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
          >
            <td class="px-4 py-3 font-medium">{{ p.member.name || p.member.member_id || "—" }}</td>
            <td class="px-4 py-3">{{ p.problem || "—" }}</td>
            <td class="px-4 py-3">{{ p.network || "—" }}</td>
            <td class="px-4 py-3" :title="fmtDateTime(p.start_at)">
              {{ p.start_at ? fmtRelative(p.start_at, now) : "—" }}
            </td>
            <td class="px-4 py-3" :title="fmtDateTime(p.end_at)">
              {{ p.end_at ? fmtRelative(p.end_at, now) : "—" }}
            </td>
            <td class="px-4 py-3">{{ p.duration ? fmtSeconds(p.duration) : "—" }}</td>
          </tr>
          <tr v-if="!filtered.length">
            <td colspan="6" class="px-4 py-6 text-center text-(--ui-text-dimmed)">
              {{ rows.length ? "No matching history" : "No solved problems yet" }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="rows.length >= 500" class="text-xs text-(--ui-text-dimmed)">
      Showing the 500 most recently solved problems.
    </p>
  </div>
  <p v-else class="text-sm text-(--ui-text-dimmed)">
    Monitor is not enabled for your organization.
  </p>
</template>

<script setup lang="ts">
import type { MonitorHistoryRow } from "~/types/api";
import { fmtDateTime, fmtRelative } from "~/utils/format";

const auth = useAuthStore();
await requireAuth();
const rows = ref<MonitorHistoryRow[]>([]);
const enabled = computed(() => !!auth.me?.features.is_nms);
if (enabled.value) {
  rows.value = await fetchMonitorHistory();
}
const now = useNow();
const search = ref("");

const filtered = computed(() => {
  const q = search.value.trim().toLowerCase();
  if (!q) return rows.value;
  return rows.value.filter((p) =>
    [p.member.name, p.member.member_id, p.problem, p.network]
      .filter(Boolean)
      .some((v) => String(v).toLowerCase().includes(q)),
  );
});

function fmtSeconds(s: number): string {
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = Math.round(s % 60);
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${sec}s`;
  return `${sec}s`;
}
</script>
