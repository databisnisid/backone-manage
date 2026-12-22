<template>
  <UDashboardPanel id="networks">
    <template #header>
      <UDashboardNavbar title="Networks">
        <template #leading>
          <UDashboardSidebarCollapse />
        </template>
        <template #trailing>
          <UButton
            v-if="auth.me?.networks.add"
            icon="i-lucide-plus"
            label="Create Network"
            @click="openCreate"
          />
        </template>
      </UDashboardNavbar>
    </template>

    <template #body>
      <div class="space-y-4 p-4">
        <UInput
          v-model="search"
          icon="i-lucide-search"
          :placeholder="auth.isSuperuser ? 'Search by name, controller or network ID…' : 'Search by name or network ID…'"
          class="max-w-sm"
        />
        <p class="text-xs text-(--ui-text-dimmed)">Showing {{ networks.length }} networks</p>
        <div class="overflow-hidden rounded-lg border border-default bg-(--ui-bg) shadow-sm">
          <table class="w-full text-sm">
            <thead>
              <tr class="border-b border-default bg-(--ui-bg-elevated) text-left text-(--ui-text-dimmed)">
                <th class="px-4 py-3 font-medium">Name</th>
                <th class="px-4 py-3 font-medium">CIDR</th>
                <th class="px-4 py-3 font-medium">Access</th>
                <th v-if="auth.isSuperuser" class="px-4 py-3 font-medium">Controller</th>
                <th class="px-4 py-3 font-medium">Members</th>
                <th class="px-4 py-3 font-medium">Routes</th>
                <th class="px-4 py-3 font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="n in filteredNetworks"
                :key="n.network_id"
                class="border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
              >
                <td class="px-4 py-3 font-medium">{{ n.name }}</td>
                <td class="px-4 py-3 font-mono text-xs text-(--ui-text-dimmed)">{{ n.ip_allocation || "—" }}</td>
                <td class="px-4 py-3">
                  <UBadge :color="n.is_public ? 'warning' : 'neutral'" variant="subtle" size="sm">
                    {{ n.is_public ? "Public" : "Private" }}
                  </UBadge>
                </td>
                <td
                  v-if="auth.isSuperuser"
                  class="px-4 py-3 text-(--ui-text-dimmed)"
                  :title="n.controller_uri"
                >{{ n.controller || "—" }}</td>
                <td class="px-4 py-3">{{ n.member_count }}</td>
                <td class="px-4 py-3">{{ n.route_count }}</td>
                <td class="px-4 py-3 flex gap-1">
                  <UButton
                    icon="i-lucide-route"
                    variant="ghost"
                    size="xs"
                    label="Routes"
                    @click="navigateTo(`/networks/${n.network_id}`)"
                  />
                  <UButton
                    v-if="auth.me?.networks.rules_view"
                    icon="i-lucide-shield-check"
                    variant="ghost"
                    size="xs"
                    label="Rules"
                    @click="navigateTo(`/networks/${n.network_id}/rules`)"
                  />
                  <UButton
                    v-if="auth.me?.networks.change"
                    icon="i-lucide-pencil"
                    variant="ghost"
                    size="xs"
                    @click="openEdit(n)"
                  />
                  <UButton
                    v-if="n.network_id"
                    icon="i-lucide-qr-code"
                    variant="ghost"
                    size="xs"
                    aria-label="QR code"
                    @click="openQr(n)"
                  />
                  <UButton
                    v-if="auth.me?.networks.delete"
                    icon="i-lucide-trash-2"
                    variant="ghost"
                    size="xs"
                    color="error"
                    aria-label="Delete network"
                    :disabled="n.member_count > 0"
                    :title="n.member_count > 0
                      ? `Remove ${n.member_count} members first`
                      : 'Delete network and its controller copy'"
                    @click="remove(n)"
                  />
                </td>
              </tr>
            </tbody>
          </table>
          <div v-if="filteredNetworks.length === 0" class="p-6 text-sm text-(--ui-text-dimmed)">No networks.</div>
        </div>
      </div>

      <UModal v-model:open="modalOpen" :title="editing ? 'Edit Network' : 'Create Network'">
        <template #body>
          <UForm :state="form" @submit="submit">
            <UFormField label="Name" name="name" required>
              <UInput v-model="form.name" placeholder="Network name" />
            </UFormField>
            <UFormField label="Description" name="description">
              <UInput v-model="form.description" placeholder="Optional description" />
            </UFormField>
            <UFormField label="IP Allocation (CIDR)" name="ip_allocation">
              <UInput v-model="form.ip_allocation" placeholder="e.g. 10.0.0.0/24" :disabled="!!editing" />
            </UFormField>
            <UFormField label="Access" name="is_public" help="Anyone holding the network ID can join. Fixed after creation.">
              <UCheckbox v-model="form.is_public" label="Public network" :disabled="!!editing" />
            </UFormField>
            <template v-if="editing">
              <UFormField label="DNS Domain" name="dns_domain">
                <UInput v-model="form.dns_domain" placeholder="e.g. corp.example.com" maxlength="127" />
              </UFormField>
              <UFormField label="DNS Servers" name="dns_servers" help="Comma separated, max 4, IPv4 or IPv6">
                <UInput v-model="form.dns_servers" placeholder="e.g. 1.1.1.1, 8.8.8.8" maxlength="200" />
              </UFormField>
            </template>
            <div v-if="formError" class="mb-3 rounded border border-error/40 bg-error/10 px-3 py-2 text-sm text-error">{{ formError }}</div>
            <div class="flex justify-end gap-2 pt-4">
              <UButton variant="outline" @click="modalOpen = false">Cancel</UButton>
              <UButton type="submit" :loading="saving">
                {{ editing ? "Update" : "Create" }}
              </UButton>
            </div>
          </UForm>
        </template>
      </UModal>
      <NetworkQrModal
        v-model:open="qrOpen"
        :network-id="qrNetwork?.network_id || ''"
        :label="qrNetwork?.name"
      />
    </template>
  </UDashboardPanel>
</template>

<script setup lang="ts">
import type { Network, NetworkDetail } from "~/types/api";
import { apiErrorText, deleteNetwork } from "~/utils/api";

const networks = ref<Network[]>([]);
const search = ref("");
const qrOpen = ref(false);
const qrNetwork = ref<Network | null>(null);
function openQr(n: Network) {
  qrNetwork.value = n;
  qrOpen.value = true;
}
const auth = useAuthStore();
await requireAuth();
if (auth.loggedIn) {
  networks.value = await api<Network[]>("/api/app/networks/");
}

const filteredNetworks = computed(() => {
  const q = search.value.trim().toLowerCase();
  if (!q) return networks.value;
  return networks.value.filter(
    (n) =>
      n.name.toLowerCase().includes(q) ||
      (n.controller ?? "").toLowerCase().includes(q) ||
      n.network_id.toLowerCase().includes(q),
  );
});

// Modal state
const modalOpen = ref(false);
const editing = ref<NetworkDetail | null>(null);
const saving = ref(false);
const formError = ref("");
const form = reactive({ name: "", description: "", ip_allocation: "", is_public: false, dns_domain: "", dns_servers: "" });

function openCreate() {
  editing.value = null;
  form.name = "";
  form.description = "";
  form.ip_allocation = "";
  form.is_public = false;
  form.dns_domain = "";
  form.dns_servers = "";
  formError.value = "";
  modalOpen.value = true;
}

async function openEdit(n: Network) {
  editing.value = n as unknown as NetworkDetail;
  form.name = n.name;
  form.description = n.description || "";
  form.ip_allocation = n.ip_allocation || "";
  modalOpen.value = true;
  form.is_public = false;
  form.dns_domain = "";
  form.dns_servers = "";
  formError.value = "";
  const detail = await fetchNetworkDetail(n.network_id);
  editing.value = detail;
  form.is_public = detail.is_public;
  form.dns_domain = detail.dns_domain || "";
  form.dns_servers = detail.dns_servers || "";
}

async function submit() {
  formError.value = "";
  saving.value = true;
  try {
    if (editing.value) {
      await updateNetwork(editing.value.network_id, {
        name: form.name,
        description: form.description,
        dns_domain: form.dns_domain,
        dns_servers: form.dns_servers,
      });
    } else {
      // V182: explicit keys only; `is_public` is write-once, so the update
      // branch above never names it.
      await createNetwork({
        name: form.name,
        description: form.description,
        ip_allocation: form.ip_allocation,
        is_public: form.is_public,
      });
    }
    modalOpen.value = false;
    networks.value = await api<Network[]>("/api/app/networks/");
  } catch (e) {
    formError.value = apiErrorText(e);
  } finally {
    saving.value = false;
  }
}

async function remove(n: Network) {
  if (!confirm(`Delete network "${n.name}"? This removes it from the controller too.`)) return;
  try {
    await deleteNetwork(n.network_id);
  } catch (e: any) {
    const body = e?.data;
    // V116: the row survives every refusal; V117 gives the SPA no force path.
    if (body?.rule === "controller_refused_delete") {
      alert("The controller refused the delete. Nothing was removed.");
      return;
    }
    if (body?.rule === "superuser_network_not_empty") {
      alert("Remove all members before deleting this network.");
      return;
    }
    if (typeof body?.members === "number") {
      alert(`Remove all ${body.members} member(s) before deleting this network.`);
      return;
    }
    if (typeof body?.webfilters === "number") {
      const names = Array.isArray(body?.webfilter_names) && body.webfilter_names.length
        ? ` (${body.webfilter_names.join(", ")})`
        : "";
      if (confirm(`This network is bound to ${body.webfilters} web filter(s)${names}.\n\nUnbind it in Web Filters?`)) {
        await navigateTo("/settings/webfilters");
      }
      return;
    }
    alert(apiErrorText(e));
    return;
  }
  networks.value = networks.value.filter((x) => x.network_id !== n.network_id);
}
</script>
