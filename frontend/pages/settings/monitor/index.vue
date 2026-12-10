<template>
  <div v-if="enabled" class="space-y-4">
    <div class="flex items-center justify-between">
      <h2 class="text-lg font-semibold">Monitor Rules</h2>
      <UButton icon="i-lucide-plus" label="Create Rule" @click="openCreate" />
    </div>
    <div class="overflow-hidden rounded-lg border border-default bg-(--ui-bg) shadow-sm">
      <table class="w-full text-sm">
        <thead>
          <tr class="border-b border-default bg-(--ui-bg-elevated) text-left text-(--ui-text-dimmed)">
            <th class="px-4 py-3 font-medium">Name</th>
            <th class="px-4 py-3 font-medium">Item</th>
            <th class="px-4 py-3 font-medium">Threshold</th>
            <th class="px-4 py-3 font-medium">Actions</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="r in rules"
            :key="r.id"
            class="border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
          >
            <td class="px-4 py-3 font-medium">{{ r.name }}</td>
            <td class="px-4 py-3">{{ r.item_name }}</td>
            <td class="px-4 py-3">{{ r.item_threshold }}</td>
            <td class="px-4 py-3">
              <div class="flex gap-1">
                <UButton icon="i-lucide-pencil" variant="ghost" size="xs" @click="openEdit(r)" />
                <UButton icon="i-lucide-trash" variant="ghost" color="error" size="xs" @click="remove(r)" />
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <UModal v-model:open="showModal" :title="editing ? 'Edit Rule' : 'Create Rule'">
      <template #body>
        <UForm :state="form" @submit="save">
          <UFormField label="Name" required>
            <UInput v-model="form.name" placeholder="Rule name" />
          </UFormField>
          <UFormField label="Monitor Item" required class="mt-3">
            <USelect v-model="form.item_id" :items="items.map(i => ({ label: i.name, value: i.item_id }))" value-key="value" />
          </UFormField>
          <UFormField label="Threshold" class="mt-3">
            <UInput v-model.number="form.item_threshold" type="number" />
          </UFormField>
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
import type { MonitorRule, MonitorItem } from "~/types/api";
import { apiErrorText } from "~/utils/api";

const auth = useAuthStore();
await requireAuth();
const enabled = computed(() => !!auth.me?.features.is_nms);

const rules = ref<MonitorRule[]>([]);
const items = ref<MonitorItem[]>([]);
if (enabled.value) {
  [rules.value, items.value] = await Promise.all([fetchMonitorRules(), fetchMonitorItems()]);
}

const showModal = ref(false);
const editing = ref<MonitorRule | null>(null);
const saving = ref(false);
const form = reactive({ name: "", item_id: "", item_threshold: 0 });

function openCreate() {
  editing.value = null;
  form.name = "";
  form.item_id = items.value[0]?.item_id ?? "";
  form.item_threshold = 0;
  showModal.value = true;
}
function openEdit(r: MonitorRule) {
  editing.value = r;
  form.name = r.name;
  form.item_id = r.item_id ?? "";
  form.item_threshold = r.item_threshold;
  showModal.value = true;
}
async function save() {
  saving.value = true;
  try {
    if (editing.value) {
      await updateMonitorRule(editing.value.id, { ...form });
    } else {
      await createMonitorRule({ ...form });
    }
    rules.value = await fetchMonitorRules();
    showModal.value = false;
  } catch (e) {
    alert(apiErrorText(e));
  } finally {
    saving.value = false;
  }
}
async function remove(r: MonitorRule) {
  if (!confirm(`Delete rule "${r.name}"?`)) return;
  await deleteMonitorRule(r.id);
  rules.value = rules.value.filter((x) => x.id !== r.id);
}
</script>
