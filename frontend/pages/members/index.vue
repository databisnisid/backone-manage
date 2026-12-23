<template>
  <UDashboardPanel id="members">
    <template #header>
      <UDashboardNavbar title="Members">
        <template #leading>
          <UDashboardSidebarCollapse />
        </template>
        <template #trailing>
          <UButton
            v-if="canAdd"
            icon="i-lucide-plus"
            label="Add Member"
            @click="openAdopt"
          />
        </template>
      </UDashboardNavbar>
    </template>

    <template #body>
      <div class="space-y-4 p-4">
        <div class="flex flex-wrap items-center gap-2">
          <UInput
            v-model="search"
            icon="i-lucide-search"
            placeholder="Search by name, member ID, or IP…"
            class="max-w-sm"
          />
          <USelect
            v-model="networkFilter"
            :items="networkFilterItems"
            aria-label="Filter by network"
            class="w-56"
          />
        </div>
        <p class="text-xs text-(--ui-text-dimmed)">
          Showing {{ members.length }} of {{ total }} members
        </p>
        <div class="overflow-hidden rounded-lg border border-default bg-(--ui-bg) shadow-sm">
          <table class="w-full text-sm">
            <thead>
              <tr class="border-b border-default bg-(--ui-bg-elevated) text-left text-(--ui-text-dimmed)">
                <th class="px-4 py-3 font-medium">Name</th>
                <th class="px-4 py-3 font-medium">Member ID</th>
                <th class="px-4 py-3 font-medium">IP</th>
                <th class="px-4 py-3 font-medium">Network</th>
                <th class="px-4 py-3 font-medium">Status</th>
                <th class="w-px whitespace-nowrap px-4 py-3 text-center font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="m in members"
                :key="m.id"
                class="cursor-pointer border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
                @click="navigateToMember(m.member_id, m.network_id)"
              >
                <td class="px-4 py-3 font-medium">{{ m.name }}</td>
                <td class="px-4 py-3 font-mono text-xs text-(--ui-text-dimmed)">{{ m.member_id }}</td>
                <td class="px-4 py-3 font-mono text-xs text-(--ui-text-dimmed)">{{ m.ipaddress || "—" }}</td>
                <td class="max-w-xs truncate px-4 py-3" :title="m.network_name || ''">{{ m.network_name || "—" }}</td>
                <td class="px-4 py-3">
                  <div class="flex flex-wrap items-center gap-1">
                    <UBadge
                      :color="m.is_online ? 'success' : 'neutral'"
                      variant="subtle"
                      size="sm"
                    >
                      <template #leading>
                        <span :class="['size-1.5 rounded-full', m.is_online ? 'bg-emerald-500' : 'bg-gray-400']" />
                      </template>
                      {{ m.is_online ? "online" : "offline" }}
                    </UBadge>
                    <!-- V102: no badge without a usable version. -->
                    <UBadge
                      v-if="m.quantum"
                      :color="m.quantum.ready ? 'success' : 'neutral'"
                      variant="subtle"
                      size="sm"
                      :title="`BackOne ${m.quantum.version}`"
                    >
                      <template #leading>
                        <UIcon
                          :name="m.quantum.ready ? 'i-lucide-atom' : 'i-lucide-lock'"
                          class="size-3.5"
                        />
                      </template>
                      {{ m.quantum.ready ? "Quantum Ready" : "Classic" }}
                    </UBadge>
                  </div>
                </td>
                <td class="w-px whitespace-nowrap px-4 py-3">
                  <div class="flex items-center justify-center gap-1">
                    <UTooltip v-if="m.ssh_url" text="Remote SSH">
                      <UButton
                        :to="m.ssh_url"
                        target="_blank"
                        rel="noreferrer"
                        icon="i-lucide-terminal"
                        size="sm"
                        color="neutral"
                        variant="outline"
                        aria-label="Remote SSH"
                        @click.stop
                      />
                    </UTooltip>
                    <UTooltip v-if="m.web_url" text="Remote web">
                      <UButton
                        :to="m.web_url"
                        target="_blank"
                        rel="noreferrer"
                        icon="i-lucide-globe"
                        size="sm"
                        color="neutral"
                        variant="outline"
                        aria-label="Remote web"
                        @click.stop
                      />
                    </UTooltip>
                  </div>
                </td>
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
                :disabled="page <= 1"
                aria-label="Previous page"
                @click="goToPage(page - 1)"
              />
              <UButton
                icon="i-lucide-chevron-right"
                size="sm"
                color="neutral"
                variant="outline"
                :disabled="page >= pageCount"
                aria-label="Next page"
                @click="goToPage(page + 1)"
              />
            </div>
          </div>
          <div v-if="members.length === 0" class="p-6 text-sm text-(--ui-text-dimmed)">No members.</div>
        </div>
      </div>

      <UModal v-model:open="modalOpen" title="Add Member">
        <template #body>
          <UForm :state="form" @submit="submit">
            <UFormField label="Network" name="network_id" required>
              <USelect v-model="form.network_id" :items="networkItems" @update:model-value="loadOptions" />
            </UFormField>
            <UFormField label="Controller member" name="member_id" required>
              <div class="flex items-center gap-2">
                <USelectMenu
                  v-model="form.member_id"
                  :items="memberItems"
                  value-key="value"
                  :filter-fields="['label']"
                  :loading="loadingOptions"
                  placeholder="Search member id or IP…"
                  class="min-w-0 flex-1"
                />
                <UTooltip text="Reload controller member list">
                  <UButton
                    icon="i-lucide-refresh-cw"
                    size="sm"
                    color="neutral"
                    variant="outline"
                    aria-label="Reload controller member list"
                    :loading="loadingOptions"
                    @click="refreshOptions"
                  />
                </UTooltip>
              </div>
            </UFormField>
            <UFormField label="Name" name="name">
              <UInput v-model="form.name" placeholder="Defaults to NET-<network> MEMBER-<id>" />
            </UFormField>
            <UFormField label="IP Address" name="ipaddress">
              <UInput v-model="form.ipaddress" placeholder="Comma-separated; must be inside the network CIDR" />
            </UFormField>
            <UFormField label="Address" name="address">
              <UInput v-model="form.address" placeholder="Resolved to a map point on save" @blur="resolveAddress" @keydown.enter="addressEnter" />
            </UFormField>
            <div class="mt-2 overflow-hidden rounded-lg border border-default">
              <MapPanel :lat="preview.lat" :lng="preview.lng" height="h-44" :zoom="15" single />
            </div>
            <p v-if="geocodeHint" class="mt-1 text-xs text-red-600">{{ geocodeHint }}</p>
            <div class="mt-3 flex gap-6">
              <UCheckbox v-model="form.is_authorized" label="Authorized" />
              <UCheckbox v-model="form.is_bridge" label="Bridge" />
            </div>
            <div v-if="error" class="mt-2 p-2 rounded bg-red-50 text-red-700 text-sm dark:bg-red-900/20 dark:text-red-400">{{ error }}</div>
            <div class="flex justify-end gap-2 pt-4">
              <UButton variant="outline" @click="modalOpen = false">Cancel</UButton>
              <UButton type="submit" :loading="saving" :disabled="!form.network_id || !form.member_id">
                Add
              </UButton>
            </div>
          </UForm>
        </template>
      </UModal>
    </template>
  </UDashboardPanel>
</template>

<script setup lang="ts">
import type { Member, MemberList, Network, ControllerMemberOption } from "~/types/api";
import { ruleMessage } from "~/utils/errors";
import {
  NETWORK_FILTER_ALL,
  readNetworkFilter,
  resolveNetworkFilter,
  writeNetworkFilter,
} from "~/utils/memberFilter";
import { baseKey, useBackendStore } from "~/stores/backend";
import type { MemberCreateBody } from "~/utils/api";

const PAGE_SIZE = 50;
const members = ref<Member[]>([]);
const search = ref("");
const networks = ref<Network[]>([]);
const filterBase = baseKey(useBackendStore().apiBase);
// V185/V186: server-side network filter, persisted per backend origin.
const networkFilter = ref(NETWORK_FILTER_ALL);
const networkFilterItems = computed(() => [
  { label: "All networks", value: NETWORK_FILTER_ALL },
  ...networks.value.map((n) => ({ label: n.name, value: n.network_id })),
]);
const page = ref(1);
const total = ref(0);
const pageSize = ref(PAGE_SIZE);
// V151: the clamp target, so the footer and the empty state agree.
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)));
const auth = useAuthStore();
await requireAuth();

/** V186: drop the saved id unless the loaded org-visible list still has it. */
function restoreNetworkFilter() {
  const saved = readNetworkFilter(filterBase);
  const resolved = resolveNetworkFilter(saved, networks.value.map((n) => n.network_id));
  if (resolved !== saved) writeNetworkFilter(filterBase, NETWORK_FILTER_ALL);
  networkFilter.value = resolved;
}

/** V147/V149: paging and search both run server-side, so a row on page 40 is
 *  found by typing its name and the search never re-filters what page 1 held. */
function listQuery(): string {
  const params = new URLSearchParams({
    page: String(page.value),
    page_size: String(pageSize.value),
  });
  const q = search.value.trim();
  if (q) params.set("q", q);
  if (networkFilter.value !== NETWORK_FILTER_ALL) params.set("network_id", networkFilter.value);
  return params.toString();
}

async function load() {
  const body = await api<MemberList>(`/api/app/members/?${listQuery()}`);
  members.value = body.rows;
  total.value = body.total;
  pageSize.value = body.page_size;
  const last = Math.max(1, Math.ceil(body.total / body.page_size));
  // V151: a shrunken total lands on the last page that has rows in one step,
  // so the view is never stranded on an empty page behind 39 Prev clicks.
  if (page.value > last && body.total > 0) {
    page.value = last;
    await load();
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
watch(networkFilter, (value) => {
  writeNetworkFilter(filterBase, value);
  page.value = 1;
  void load();
});

async function loadNetworks() {
  networks.value = await api<Network[]>("/api/app/networks/");
  restoreNetworkFilter();
}

if (auth.loggedIn) {
  // V186: restore before the first paged request, so only one filtered
  // request fires and the unfiltered page never flashes.
  await loadNetworks();
  await load();
}
function navigateToMember(id: string, networkId?: string) {
  const qs = networkId ? `?network_id=${encodeURIComponent(networkId)}` : "";
  navigateTo(`/members/${encodeURIComponent(id)}${qs}`);
}

// Capability comes from the server (§C); the view re-checks, so this only
// keeps a dead button off the screen.
const canAdd = computed(() => auth.me?.permissions?.members_add === true);

const modalOpen = ref(false);
const saving = ref(false);
const loadingOptions = ref(false);
const error = ref("");

// V138/V142: a tick merges the server-derived fields onto rows already on
// screen — never a wholesale replace, so an open modal and the row order hold.
usePolledMembers(
  (rows) => {
    const byId = new Map(rows.map((r) => [r.id, r]));
    for (const m of members.value) {
      const fresh = byId.get(m.id);
      if (fresh) mergeMemberRow(m, fresh);
    }
  },
  () => modalOpen.value,
  () => `?${listQuery()}`,
);
const form = reactive({
  network_id: "",
  member_id: "",
  name: "",
  ipaddress: "",
  address: "",
  is_authorized: true,
  is_bridge: false,
});
const options = ref<ControllerMemberOption[]>([]);

const networkItems = computed(() =>
  networks.value.map((n) => ({ label: n.name, value: n.network_id })),
);
const memberItems = computed(() =>
  options.value.map((o) => ({
    label: `${o.member_id}${o.authorized ? "" : " (pending)"}${o.ipaddress ? ` · ${o.ipaddress}` : ""}`,
    value: o.member_id,
  })),
);

/** V136: the seed is what adoption will write - controller truth, overridable. */
function applyOption(o?: ControllerMemberOption) {
  form.ipaddress = o?.ipaddress || "";
  form.is_authorized = o ? o.authorized : true;
  form.is_bridge = o ? o.is_bridge : false;
}

// Keyed on the id, not the option object: a list refresh replaces the objects
// while keeping the selection, and that must not overwrite typed values.
watch(
  () => form.member_id,
  (id) => applyOption(options.value.find((o) => o.member_id === id)),
);

const preview = ref<{ lat: number | null; lng: number | null }>({ lat: null, lng: null });
const geocodeHint = ref("");
/** Blur previews only (V137): the server still resolves `address` on submit.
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
    geocodeHint.value = ruleMessage(e) || "Address not found";
  }
}

/** Enter previews without submitting; bail on IME composition first (V137). */
function addressEnter(e: KeyboardEvent) {
  if (e.isComposing || e.keyCode === 229) return;
  e.preventDefault();
  resolveAddress();
}

async function openAdopt() {
  error.value = "";
  form.member_id = "";
  form.name = "";
  form.address = "";
  form.ipaddress = "";
  form.is_authorized = true;
  form.is_bridge = false;
  preview.value = { lat: null, lng: null };
  geocodeHint.value = "";
  options.value = [];
  modalOpen.value = true;
  if (!networks.value.length) {
    networks.value = await api<Network[]>("/api/app/networks/");
    restoreNetworkFilter();
  }
  if (!form.network_id && networks.value.length) {
    form.network_id = networks.value[0].network_id;
  }
  // Every open refetches: a retained network id is not a reason to show a
  // list frozen at the first open (§V123).
  await refreshOptions();
}
/** Fetch only; keeps the selection while the fresh list still has it (§V123). */
async function refreshOptions() {
  if (!form.network_id) return;
  const previous = form.member_id;
  loadingOptions.value = true;
  error.value = "";
  try {
    const fresh = await fetchControllerMembers(form.network_id);
    options.value = fresh;
    form.member_id = fresh.some((o) => o.member_id === previous) ? previous : "";
  } catch (e: any) {
    // Keep the previous list and selection: a controller timeout must never
    // read as "nobody joined".
    error.value = e?.data?.error || "Could not reach the controller";
  } finally {
    loadingOptions.value = false;
  }
}

/** Network changed: the old selection belongs to another network. */
async function loadOptions() {
  form.member_id = "";
  options.value = [];
  await refreshOptions();
}

async function submit() {
  saving.value = true;
  error.value = "";
  try {
    const body: MemberCreateBody = {
      network_id: form.network_id,
      member_id: form.member_id,
      ipaddress: form.ipaddress.trim() || undefined,
      is_authorized: form.is_authorized,
      is_bridge: form.is_bridge,
    };
    if (form.name) body.name = form.name;
    const address = form.address.trim();
    if (address) body.address = address;
    await createMember(body);
    modalOpen.value = false;
    // §V134: the detail page is the proof the row exists as written.
    navigateTo(
      `/members/${encodeURIComponent(form.member_id)}?network_id=${encodeURIComponent(form.network_id)}`,
    );
  } catch (e) {
    error.value = ruleMessage(e);
  } finally {
    saving.value = false;
  }
}
</script>
