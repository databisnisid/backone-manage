<template>
  <div v-if="enabled" class="space-y-4">
    <div class="flex items-center justify-between">
      <h2 class="text-lg font-semibold">Monitor Items</h2>
      <UButton v-if="auth.isSuperuser" icon="i-lucide-plus" label="Create Item" @click="openCreate" />
    </div>
    <div class="overflow-hidden rounded-lg border border-default bg-(--ui-bg) shadow-sm">
      <table class="w-full text-sm">
        <thead>
          <tr class="border-b border-default bg-(--ui-bg-elevated) text-left text-(--ui-text-dimmed)">
            <th class="px-4 py-3 font-medium">Item</th>
            <th class="px-4 py-3 font-medium">Keyword</th>
            <th v-if="auth.isSuperuser" class="px-4 py-3 font-medium">Actions</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="i in items"
            :key="i.id"
            class="border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
          >
            <td class="px-4 py-3 font-medium">{{ i.name }}</td>
            <td class="px-4 py-3 font-mono text-xs">{{ i.item_id }}</td>
            <td v-if="auth.isSuperuser" class="px-4 py-3">
              <div class="flex justify-end gap-2">
                <UButton icon="i-lucide-pencil" color="neutral" variant="ghost" @click="openEdit(i)" />
                <UButton icon="i-lucide-trash" color="error" variant="ghost" @click="remove(i)" />
              </div>
            </td>
          </tr>
          <tr v-if="!items.length">
            <td :colspan="auth.isSuperuser ? 3 : 2" class="px-4 py-6 text-center text-(--ui-text-dimmed)">
              No monitor items
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <UModal v-model:open="showModal" :title="editing ? 'Edit Monitor Item' : 'Create Monitor Item'">
      <template #body>
        <UForm :state="form" class="space-y-3" @submit="save">
          <UFormField label="Item" required>
            <UInput v-model="form.name" placeholder="CPU Usage" />
          </UFormField>
          <UFormField label="Keyword" required>
            <UInput v-model="form.item_id" placeholder="cpu_usage" />
          </UFormField>
          <p v-if="error" class="text-sm text-red-600">{{ error }}</p>
        </UForm>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2">
          <UButton label="Cancel" color="neutral" variant="outline" @click="showModal = false" />
          <UButton label="Save" :loading="saving" @click="save" />
        </div>
      </template>
    </UModal>
  </div>
  <p v-else class="text-sm text-(--ui-text-dimmed)">
    Monitor is not enabled for your organization.
  </p>
</template>

<script setup lang="ts">
import type { MonitorItem } from "~/types/api";
import { apiErrorText } from "~/utils/api";

const auth = useAuthStore();
await requireAuth();
const enabled = computed(() => !!auth.me?.features.is_nms);
const items = ref<MonitorItem[]>([]);
const error = ref("");
if (enabled.value) {
  items.value = await fetchMonitorItems();
}

const showModal = ref(false);
const saving = ref(false);
const editing = ref<MonitorItem | null>(null);
const form = reactive({ name: "", item_id: "" });

function openCreate() {
  editing.value = null;
  error.value = "";
  Object.assign(form, { name: "", item_id: "" });
  showModal.value = true;
}

function openEdit(i: MonitorItem) {
  editing.value = i;
  error.value = "";
  Object.assign(form, { name: i.name, item_id: i.item_id });
  showModal.value = true;
}

async function save() {
  saving.value = true;
  error.value = "";
  try {
    if (editing.value) {
      const updated = await updateMonitorItem(editing.value.id, { ...form });
      items.value = items.value.map((x) => (x.id === updated.id ? updated : x));
    } else {
      items.value.push(await createMonitorItem({ ...form }));
    }
    showModal.value = false;
  } catch (e) {
    error.value = apiErrorText(e);
  } finally {
    saving.value = false;
  }
}

async function remove(i: MonitorItem) {
  if (!confirm(`Delete monitor item "${i.name}"?`)) return;
  try {
    await deleteMonitorItem(i.id);
    items.value = items.value.filter((x) => x.id !== i.id);
  } catch (e) {
    alert(apiErrorText(e));
  }
}
</script>
