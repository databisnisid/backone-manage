<template>
  <div class="space-y-4">
    <div class="flex items-center justify-between">
      <h2 class="text-lg font-semibold">Branding</h2>
      <UButton icon="i-lucide-refresh-cw" color="neutral" variant="outline" label="Reload" @click="reload" />
    </div>
    <p class="text-sm text-(--ui-text-dimmed)">
      The brand on the login screen and app shell comes from the site bound to the API host
      ({{ apiHost }}). Edit it here; the SPA reads it at load time.
    </p>

    <div v-if="orgs.length" class="space-y-4 rounded-lg border border-default bg-(--ui-bg) p-4 shadow-sm">
      <UFormField label="Organization">
        <USelect v-model="orgId" :items="orgOptions" value-key="value" placeholder="Select organization" />
      </UFormField>

      <template v-if="selected">
        <UFormField :label="`Title (site ${selected.site ? `${selected.site.hostname}:${selected.site.port}` : 'not bound'})`">
          <div class="flex gap-2">
            <UInput v-model="siteName" :disabled="!selected.site" maxlength="255" placeholder="Nexus Network" />
            <UButton label="Save title" :loading="savingTitle" :disabled="!selected.site" @click="saveTitle" />
          </div>
        </UFormField>

        <div class="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <UFormField v-for="img in IMAGE_FIELDS" :key="img.field" :label="img.label">
            <div class="space-y-2">
              <img
                v-if="selected[img.field]"
                :src="selected[img.field]!.url"
                :alt="img.label"
                class="h-12 w-auto max-w-full rounded border border-default bg-(--ui-bg-elevated) object-contain p-1"
              >
              <span v-else class="block text-xs text-(--ui-text-dimmed)">Not set — SPA keeps its bundled asset</span>
              <div class="flex items-center gap-2">
                <label class="cursor-pointer rounded border border-default px-2 py-1 text-xs">
                  Upload
                  <input type="file" class="hidden" accept=".png,.jpg,.jpeg,.gif,.webp,.ico" @change="(e) => upload(img.field, e)">
                </label>
                <UButton v-if="selected[img.field]" icon="i-lucide-x" size="xs" color="neutral" variant="ghost" @click="clear(img.field)" />
              </div>
            </div>
          </UFormField>
        </div>

        <p v-if="hint" class="text-xs text-(--ui-text-dimmed)">{{ hint }}</p>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { OrgWithDevices } from "~/types/api";
import {
  apiErrorText,
  createSite,
  fetchOrganizationsDevices,
  fetchSites,
  setOrganizationImage,
  updateOrganization,
} from "~/utils/api";

// Image keys map 1:1 onto the three Organizations FK fields; the API 404s others.
const IMAGE_FIELDS = [
  { field: "logo", label: "Login logo (512×128)" },
  { field: "logo_dashboard", label: "Shell logo (512×512)" },
  { field: "favicon", label: "Favicon (.ico)" },
] as const;

const auth = useAuthStore();
const branding = useBrandingStore();
const backend = useBackendStore();
const loggedIn = await requireAuth();
if (loggedIn && !auth.isSuperuser) window.location.assign("/settings");

const orgs = ref<OrgWithDevices[]>([]);
const orgId = ref<number | null>(null);
const siteName = ref("");
const savingTitle = ref(false);
const hint = ref("");

const selected = computed(() => orgs.value.find((o) => o.id === orgId.value) ?? null);
const orgOptions = computed(() => orgs.value.map((o) => ({ label: o.name, value: o.id })));
// §V97: the brand is resolved from the API host server-side, so that is the
// site this page has to edit - never the SPA's own host.
const apiHost = computed(() => {
  try {
    return new URL(backend.apiBase || window.location.origin).host;
  } catch {
    return window.location.host;
  }
});

watch(orgId, () => {
  siteName.value = selected.value?.site?.site_name ?? "";
});

async function reload() {
  const [all, sites] = await Promise.all([fetchOrganizationsDevices(), fetchSites()]);
  orgs.value = all;
  // Same order the endpoint uses: exact host, then the default site.
  const host = apiHost.value.split(":")[0];
  const defaultSite = sites.find((s) => s.is_default_site)?.id;
  orgId.value =
    all.find((o) => o.site?.hostname === host)?.id
    ?? all.find((o) => o.site?.id === defaultSite)?.id
    ?? all.find((o) => o.site)?.id
    ?? all[0]?.id
    ?? null;
  siteName.value = selected.value?.site?.site_name ?? "";
  branding.reset();
  await branding.ensureInit();
}

if (loggedIn) await reload();

/** A title lands on a `Site`, so bind one first (§T71 400s otherwise). */
async function ensureSite(org: OrgWithDevices) {
  if (org.site) return;
  const site = await createSite({ hostname: apiHost.value.split(":")[0]!, port: 80, site_name: org.name });
  org.site = { id: site.id, hostname: site.hostname, port: site.port, site_name: site.site_name };
}

async function saveTitle() {
  const org = selected.value;
  if (!org) return;
  savingTitle.value = true;
  try {
    await ensureSite(org);
    Object.assign(org, await updateOrganization(org.id, { site_name: siteName.value.trim() }));
    await refreshBrand();
    hint.value = "Saved. The SPA picks the new brand up on its next load.";
  } catch (e) {
    alert(apiErrorText(e));
  } finally {
    savingTitle.value = false;
  }
}

async function refreshBrand() {
  orgs.value = await fetchOrganizationsDevices();
  branding.reset();
  await branding.ensureInit();
}

async function upload(field: string, event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file || !selected.value) return;
  try {
    await setOrganizationImage(selected.value.id, field, file);
    await refreshBrand();
  } catch (e) {
    alert(apiErrorText(e));
  } finally {
    input.value = "";
  }
}

async function clear(field: string) {
  if (!selected.value) return;
  try {
    await setOrganizationImage(selected.value.id, field, null);
    await refreshBrand();
  } catch (e) {
    alert(apiErrorText(e));
  }
}
</script>
