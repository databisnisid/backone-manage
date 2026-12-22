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
        <p v-if="error" class="text-sm text-(--ui-color-error-500)">{{ error }}</p>
        <p class="text-xs text-(--ui-text-dimmed)">
          Showing {{ rows.length }} of {{ total }} snapshots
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
                v-for="r in rows"
                :key="r.member_id"
                class="cursor-pointer border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
                @click="navigateToMember(r.member_id, r.network_id)"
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
                <td class="px-4 py-3 text-xs text-(--ui-text-dimmed)" :title="fmtDateTime(r.updated_at)">
                  {{ fmtRelative(r.updated_at, now) }}
                </td>
              </tr>
              <tr v-if="!rows.length">
                <td colspan="8" class="px-4 py-6 text-center text-(--ui-text-dimmed)">No telemetry</td>
              </tr>
            </tbody>
          </table>
          <div
            v-if="total > pageSize"
            class="flex items-center justify-between border-t border-default px-4 py-3 text-sm"
          >
            <span class="text-(--ui-text-dimmed)">Page {{ page }} of {{ pageCount }}</span>
            <div class="flex items-center gap-2">
              <UButton
                icon="i-lucide-chevron-left"
                size="sm"
                color="neutral"
                variant="outline"
                :disabled="page <= 1 || loading"
                aria-label="Previous page"
                @click="goToPage(page - 1)"
              />
              <UButton
                icon="i-lucide-chevron-right"
                size="sm"
                color="neutral"
                variant="outline"
                :disabled="page >= pageCount || loading"
                aria-label="Next page"
                @click="goToPage(page + 1)"
              />
            </div>
          </div>
        </div>
      </div>
    </template>
  </UDashboardPanel>
</template>

<script setup lang="ts">
import type { MqttTelemetryRow } from "~/types/api";

const search = ref("");
const rows = ref<MqttTelemetryRow[]>([]);
const total = ref(0);
const page = ref(1);
const pageSize = ref(50);
const loading = ref(false);
const error = ref("");

const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)));

const auth = useAuthStore();
const loggedIn = await requireAuth();

// V172: paging and search both run server-side, so a row on page 40 is found
// by typing its name and the page never re-filters what a fetch returned.
async function load() {
  loading.value = true;
  error.value = "";
  try {
    const body = await fetchMqttRows({
      page: page.value,
      page_size: pageSize.value,
      q: search.value,
    });
    rows.value = body.rows;
    total.value = body.total;
    pageSize.value = body.page_size;
    const last = Math.max(1, Math.ceil(body.total / body.page_size));
    // V151: a shrunken total lands on the last page that has rows in one
    // step, so the view is never stranded on an empty page.
    if (page.value > last && body.total > 0) {
      page.value = last;
      await load();
    }
  } catch (e) {
    error.value = apiErrorText(e);
  } finally {
    loading.value = false;
  }
}

function goToPage(next: number) {
  if (next < 1 || next > pageCount.value || next === page.value) return;
  page.value = next;
  void load();
}

let searchTimer: ReturnType<typeof setTimeout> | null = null;
watch(search, () => {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    searchTimer = null;
    page.value = 1;
    void load();
  }, 250);
});

// V124: the nav entry is hidden for the same condition, so a direct URL is
// the only way here - the backend also 403s. Members keep their telemetry.
if (!loggedIn) {
  // requireAuth already redirected to /login/.
} else if (auth.me?.permissions.mqtt_view) {
  await load();
} else {
  window.location.assign("/");
}

import { fmtDateTime, fmtRelative } from "~/utils/format";

// V73: relative labels must advance while the tab stays open.
const now = useNow();

function navigateToMember(id: string, networkId?: string | null) {
  const qs = networkId ? `?network_id=${encodeURIComponent(networkId)}` : "";
  navigateTo(`/members/${encodeURIComponent(id)}${qs}`);
}
</script>
