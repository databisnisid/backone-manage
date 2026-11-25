<template>
  <div class="space-y-4">
    <div class="flex items-center justify-between">
      <h2 class="text-lg font-semibold">Licenses</h2>
      <div class="flex items-center gap-2">
        <input
          ref="fileInput"
          type="file"
          accept=".lic,application/octet-stream"
          class="hidden"
          @change="onFilePicked"
        />
        <UButton icon="i-lucide-upload" label="Upload License" :loading="uploading" @click="fileInput?.click()" />
      </div>
    </div>

    <p v-if="message" :class="message.ok ? 'text-success text-sm' : 'text-error text-sm'">
      {{ message.text }}
    </p>

    <div class="overflow-hidden rounded-lg border border-default bg-(--ui-bg) shadow-sm">
      <table class="w-full text-sm">
        <thead>
          <tr class="border-b border-default bg-(--ui-bg-elevated) text-left text-(--ui-text-dimmed)">
            <th class="px-4 py-3 font-medium">Node ID</th>
            <th class="px-4 py-3 font-medium">Org UUID</th>
            <th class="px-4 py-3 font-medium">Block Rule</th>
            <th class="px-4 py-3 font-medium">Created</th>
            <th class="px-4 py-3 font-medium">Actions</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="l in licenses"
            :key="l.id"
            class="border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
          >
            <td class="px-4 py-3 font-mono text-xs font-medium">{{ l.node_id }}</td>
            <td class="px-4 py-3 font-mono text-xs text-(--ui-text-dimmed)">{{ l.organization_uuid || "—" }}</td>
            <td class="px-4 py-3">{{ l.is_block_rule ? "Yes" : "No" }}</td>
            <td class="px-4 py-3 text-xs text-(--ui-text-dimmed)">{{ fmtDate(l.created_at) }}</td>
            <td class="px-4 py-3">
              <div class="flex gap-1">
                <UButton icon="i-lucide-download" variant="ghost" size="xs" title="Download .lic" @click="download(l)" />
                <UButton icon="i-lucide-trash" variant="ghost" color="error" size="xs" @click="remove(l)" />
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { LicenseItem } from "~/types/api";
import { apiErrorText } from "~/utils/api";
import { fmtDate } from "~/utils/format";

const licenses = ref<LicenseItem[]>([]);
licenses.value = await fetchLicenses();

const fileInput = ref<HTMLInputElement | null>(null);
const uploading = ref(false);
const message = ref<{ ok: boolean; text: string } | null>(null);

/** A rejected `.lic` answers 400 with `{status, msg}`; `msg` is the useful part. */
function uploadErrorText(e: unknown) {
  const data = (e as { data?: { msg?: string } })?.data;
  return data?.msg ?? apiErrorText(e);
}

/** Upload is the only write path: the vendor `.lic` file, validated server-side. */
async function onFilePicked(ev: Event) {
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  uploading.value = true;
  message.value = null;
  try {
    const res = await uploadLicense(file);
    message.value = { ok: true, text: res.msg };
    licenses.value = await fetchLicenses();
  } catch (e) {
    message.value = { ok: false, text: uploadErrorText(e) };
  } finally {
    uploading.value = false;
  }
}

async function download(l: LicenseItem) {
  const href = await downloadLicense(l.id);
  const a = document.createElement("a");
  a.href = href;
  a.download = `${l.organization_uuid || "license"}.lic`;
  a.click();
  URL.revokeObjectURL(href);
}

async function remove(l: LicenseItem) {
  if (!confirm(`Delete license for ${l.organization_uuid || l.node_id}?`)) return;
  await deleteLicense(l.id);
  licenses.value = licenses.value.filter((x) => x.id !== l.id);
}
</script>
