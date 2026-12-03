<template>
  <div class="space-y-4">
    <div class="flex items-center justify-between">
      <h2 class="text-lg font-semibold">Organizations</h2>
      <UButton icon="i-lucide-plus" label="Create Organization" @click="openCreate" />
    </div>

    <div class="overflow-hidden rounded-lg border border-default bg-(--ui-bg) shadow-sm">
      <table class="w-full text-sm">
        <thead>
          <tr class="border-b border-default bg-(--ui-bg-elevated) text-left text-(--ui-text-dimmed)">
            <th class="px-4 py-3 font-medium">Name</th>
            <th class="px-4 py-3 font-medium">Controller</th>
            <th class="px-4 py-3 font-medium">Features</th>
            <th class="px-4 py-3 font-medium">Site</th>
            <th class="px-4 py-3 font-medium">Devices</th>
            <th class="px-4 py-3 font-medium">Actions</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="org in orgs"
            :key="org.id"
            class="border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
          >
            <td class="px-4 py-3 font-medium">
              <div class="flex items-center gap-2">
                <img v-if="org.logo" :src="org.logo.url" :alt="org.name" class="h-6 w-auto max-w-24" >
                <span>{{ org.name }}</span>
                <UBadge v-if="org.is_no_org" color="neutral" variant="subtle" size="sm">no org</UBadge>
              </div>
            </td>
            <td class="px-4 py-3">{{ org.controller?.name ?? "—" }}</td>
            <td class="px-4 py-3">{{ org.features?.name ?? "—" }}</td>
            <td class="px-4 py-3">
              {{ org.site ? `${org.site.hostname}:${org.site.port}` : "—" }}
            </td>
            <td class="px-4 py-3">{{ org.devices.length }}</td>
            <td class="px-4 py-3">
              <div class="flex justify-end gap-2">
                <UButton icon="i-lucide-pencil" color="neutral" variant="ghost" @click="openEdit(org)" />
                <UButton icon="i-lucide-trash" color="error" variant="ghost" @click="remove(org)" />
              </div>
            </td>
          </tr>
          <tr v-if="!orgs.length">
            <td colspan="6" class="px-4 py-6 text-center text-(--ui-text-dimmed)">No organizations</td>
          </tr>
        </tbody>
      </table>
    </div>

    <UModal v-model:open="showModal" :title="editing ? 'Edit Organization' : 'Create Organization'" size="xl">
      <template #body>
        <UForm class="space-y-3">
          <UFormField label="Name">
            <UInput v-model="form.name" />
          </UFormField>
          <UFormField label="Features">
            <USelect v-model="form.features" :items="featureOptions" value-key="value" placeholder="Select features" />
          </UFormField>
          <UFormField label="Controller">
            <USelect v-model="form.controller" :items="controllerOptions" value-key="value" placeholder="None" />
          </UFormField>
          <UFormField label="Site">
            <USelect v-model="form.site" :items="siteOptions" value-key="value" placeholder="None" />
          </UFormField>
          <UFormField v-if="form.site" label="Site name (brand title)">
            <UInput v-model="form.site_name" placeholder="Nexus Network" maxlength="255" />
          </UFormField>
          <UFormField label="No-org tenant">
            <USwitch v-model="form.is_no_org" />
          </UFormField>
          <div v-if="editing" class="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <UFormField v-for="img in IMAGE_FIELDS" :key="img.field" :label="img.label">
              <div class="flex items-center gap-2">
                <img v-if="editing[img.field]" :src="editing[img.field]!.url" :alt="img.label" class="h-8 w-auto max-w-24" >
                <label class="cursor-pointer rounded border border-default px-2 py-1 text-xs">
                  Upload
                  <input
                    type="file"
                    class="hidden"
                    accept=".png,.jpg,.jpeg,.gif,.webp,.ico"
                    @change="(e) => uploadImage(img.field, e)"
                  >
                </label>
                <UButton
                  v-if="editing[img.field]"
                  icon="i-lucide-x"
                  size="xs"
                  color="neutral"
                  variant="ghost"
                  @click="clearImage(img.field)"
                />
              </div>
            </UFormField>
          </div>
        </UForm>
        <div class="mt-4 space-y-2 border-t border-default pt-3">
          <div class="flex items-center justify-between">
            <span class="text-sm font-medium">Create site</span>
            <UButton icon="i-lucide-plus" size="xs" color="neutral" variant="outline" label="New site" @click="createSiteForForm" />
          </div>
          <div v-if="newSite" class="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <UInput v-model="newSite.hostname" placeholder="hostname" />
            <UInput v-model.number="newSite.port" type="number" min="1" placeholder="port" />
            <UInput v-model="newSite.site_name" placeholder="site name" />
          </div>
        </div>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2">
          <UButton label="Cancel" color="neutral" variant="outline" @click="showModal = false" />
          <UButton label="Save" :loading="saving" @click="save" />
        </div>
      </template>
    </UModal>
  </div>
</template>

<script setup lang="ts">
import type { Controller, Feature, OrgWithDevices, SiteItem } from "~/types/api";
import { apiErrorText } from "~/utils/api";

// Image keys are the three Organizations FK fields; the API 404s anything else.
const IMAGE_FIELDS = [
  { field: "logo", label: "Logo" },
  { field: "logo_dashboard", label: "Dashboard Logo" },
  { field: "favicon", label: "Favicon" },
] as const;

const orgs = ref<OrgWithDevices[]>([]);
const controllers = ref<Controller[]>([]);
const features = ref<Feature[]>([]);
const sites = ref<SiteItem[]>([]);

const auth = useAuthStore();
await requireAuth();
if (auth.loggedIn) {
  [orgs.value, controllers.value, features.value, sites.value] = await Promise.all([
    fetchOrganizationsDevices(),
    fetchControllers(),
    fetchFeatures(),
    fetchSites(),
  ]);
}

const featureOptions = computed(() => features.value.map((f) => ({ label: f.name, value: f.id })));
const controllerOptions = computed(() =>
  controllers.value.map((c) => ({ label: c.name, value: c.id })),
);
// A site already bound elsewhere would 400; hide it instead of offering it.
const siteOptions = computed(() =>
  sites.value
    .filter((s) => !s.is_default_site && (s.bound_org === null || s.bound_org === editing.value?.id))
    .map((s) => ({ label: `${s.hostname}:${s.port}`, value: s.id })),
);

const showModal = ref(false);
const saving = ref(false);
const editing = ref<OrgWithDevices | null>(null);
const newSite = ref<{ hostname: string; port: number; site_name: string } | null>(null);
const form = reactive<{
  name: string;
  features: number | null;
  controller: number | null;
  site: number | null;
  site_name: string;
  is_no_org: boolean;
}>({ name: "", features: null, controller: null, site: null, site_name: "", is_no_org: false });

function openCreate() {
  editing.value = null;
  newSite.value = null;
  Object.assign(form, { name: "", features: null, controller: null, site: null, site_name: "", is_no_org: false });
  showModal.value = true;
}

function openEdit(org: OrgWithDevices) {
  editing.value = org;
  newSite.value = null;
  Object.assign(form, {
    name: org.name,
    features: org.features?.id ?? null,
    controller: org.controller?.id ?? null,
    site: org.site?.id ?? null,
    site_name: org.site?.site_name ?? "",
  });
  showModal.value = true;
}

function createSiteForForm() {
  newSite.value = { hostname: "", port: 80, site_name: "" };
}

async function persistSite() {
  if (!newSite.value) return;
  const site = await createSite(newSite.value);
  sites.value.push(site);
  form.site = site.id;
  newSite.value = null;
}

async function save() {
  saving.value = true;
  try {
    // `features` is mandatory on create: the model would otherwise fall back to
    // Features id 1 behind the caller's back.
    if (!form.features) throw new Error("Features is required");
    await persistSite();
    const body = {
      name: form.name,
      features: form.features,
      controller: form.controller,
      site: form.site,
      is_no_org: form.is_no_org,
      // §T71: the brand title lives on the bound Site, not on Organizations.
      ...(form.site && form.site_name.trim() ? { site_name: form.site_name.trim() } : {}),
    };
    const saved = editing.value
      ? await updateOrganization(editing.value.id, body)
      : await createOrganization(body);
    orgs.value = editing.value
      ? orgs.value.map((o) => (o.id === saved.id ? saved : o))
      : [...orgs.value, saved];
    showModal.value = false;
  } catch (e) {
    alert(apiErrorText(e));
  } finally {
    saving.value = false;
  }
}

async function remove(org: OrgWithDevices) {
  if (!confirm(`Delete organization "${org.name}"?`)) return;
  try {
    await deleteOrganization(org.id);
    orgs.value = orgs.value.filter((o) => o.id !== org.id);
  } catch (e) {
    alert(apiErrorText(e));
  }
}

async function uploadImage(field: string, event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file || !editing.value) return;
  try {
    await setOrganizationImage(editing.value.id, field, file);
    const refreshed = await fetchOrganizationsDevices();
    orgs.value = refreshed;
    editing.value = refreshed.find((o) => o.id === editing.value!.id) ?? null;
  } catch (e) {
    alert(apiErrorText(e));
  } finally {
    input.value = "";
  }
}

async function clearImage(field: string) {
  if (!editing.value) return;
  try {
    await setOrganizationImage(editing.value.id, field, null);
    const refreshed = await fetchOrganizationsDevices();
    orgs.value = refreshed;
    editing.value = refreshed.find((o) => o.id === editing.value!.id) ?? null;
  } catch (e) {
    alert(apiErrorText(e));
  }
}
</script>
