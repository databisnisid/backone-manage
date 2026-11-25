<template>
  <div class="space-y-4">
    <div class="flex items-center justify-between">
      <h2 class="text-lg font-semibold">Group Organizations</h2>
      <UButton icon="i-lucide-plus" label="Create Group" @click="openCreate" />
    </div>

    <div class="overflow-hidden rounded-lg border border-default bg-(--ui-bg) shadow-sm">
      <table class="w-full text-sm">
        <thead>
          <tr class="border-b border-default bg-(--ui-bg-elevated) text-left text-(--ui-text-dimmed)">
            <th class="px-4 py-3 font-medium">Name</th>
            <th class="px-4 py-3 font-medium">Main Organization</th>
            <th class="px-4 py-3 font-medium">Member Organizations</th>
            <th class="px-4 py-3 font-medium">Actions</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="g in groups"
            :key="g.id"
            class="border-b border-default last:border-0 hover:bg-(--ui-bg-elevated)"
          >
            <td class="px-4 py-3 font-medium">{{ g.name }}</td>
            <td class="px-4 py-3">{{ g.main_org.name }}</td>
            <!-- Membership only: the SPA's member_qs() ignores group membership,
                 so any derived member count here would disagree with it. -->
            <td class="px-4 py-3">
              {{ g.member_org.length ? g.member_org.map((m) => m.name).join(", ") : "—" }}
            </td>
            <td class="px-4 py-3">
              <div class="flex justify-end gap-2">
                <UButton icon="i-lucide-pencil" color="neutral" variant="ghost" @click="openEdit(g)" />
                <UButton icon="i-lucide-trash" color="error" variant="ghost" @click="remove(g)" />
              </div>
            </td>
          </tr>
          <tr v-if="!groups.length">
            <td colspan="4" class="px-4 py-6 text-center text-(--ui-text-dimmed)">No group organizations</td>
          </tr>
        </tbody>
      </table>
    </div>

    <UModal v-model:open="showModal" :title="editing ? 'Edit Group Organization' : 'Create Group Organization'" size="xl">
      <template #body>
        <UForm class="space-y-3">
          <UFormField label="Name">
            <UInput v-model="form.name" />
          </UFormField>
          <UFormField label="Main Organization">
            <USelect v-model="form.main_org" :items="mainOrgOptions" value-key="value" placeholder="Select organization" />
          </UFormField>
          <UFormField label="Member Organizations">
            <USelectMenu
              v-model="form.member_org"
              :items="memberOrgOptions"
              value-key="value"
              multiple
              placeholder="Select organizations"
            />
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
</template>

<script setup lang="ts">
import type { GroupOrg, OrgWithDevices } from "~/types/api";
import { apiErrorText } from "~/utils/api";

const groups = ref<GroupOrg[]>([]);
const orgs = ref<OrgWithDevices[]>([]);

const auth = useAuthStore();
await requireAuth();
if (auth.loggedIn) {
  [groups.value, orgs.value] = await Promise.all([fetchGroupOrgs(), fetchOrganizationsDevices()]);
}

// is_no_org tenants are not selectable anywhere in a group (§V83).
const selectable = computed(() => orgs.value.filter((o) => !o.is_no_org));
const mainOrgOptions = computed(() =>
  selectable.value
    .filter((o) => !editing.value || o.id === editing.value.main_org.id || !groups.value.some((g) => g.main_org.id === o.id))
    .map((o) => ({ label: o.name, value: o.id })),
);
const memberOrgOptions = computed(() =>
  selectable.value
    .filter((o) => o.id !== form.main_org)
    .map((o) => ({ label: o.name, value: o.id })),
);

const showModal = ref(false);
const saving = ref(false);
const editing = ref<GroupOrg | null>(null);
const form = reactive<{ name: string; main_org: number | null; member_org: number[] }>({
  name: "",
  main_org: null,
  member_org: [],
});

function openCreate() {
  editing.value = null;
  Object.assign(form, { name: "", main_org: null, member_org: [] });
  showModal.value = true;
}

function openEdit(g: GroupOrg) {
  editing.value = g;
  Object.assign(form, {
    name: g.name,
    main_org: g.main_org.id,
    member_org: g.member_org.map((m) => m.id),
  });
  showModal.value = true;
}

async function save() {
  saving.value = true;
  try {
    if (!form.main_org) throw new Error("Main organization is required");
    const body = {
      name: form.name,
      main_org: form.main_org,
      // A stale selection can still hold the previous main org; drop it so the
      // server's "main org cannot also be a member" check never fires by accident.
      member_org: form.member_org.filter((id) => id !== form.main_org),
    };
    const saved = editing.value
      ? await updateGroupOrg(editing.value.id, body)
      : await createGroupOrg(body);
    if (editing.value) {
      groups.value = groups.value.map((g) => (g.id === saved.id ? saved : g));
    } else {
      groups.value = [...groups.value, saved];
    }
    showModal.value = false;
  } catch (e) {
    alert(apiErrorText(e));
  } finally {
    saving.value = false;
  }
}

async function remove(g: GroupOrg) {
  if (!confirm(`Delete group organization "${g.name}"?`)) return;
  try {
    await deleteGroupOrg(g.id);
    groups.value = groups.value.filter((x) => x.id !== g.id);
  } catch (e) {
    alert(apiErrorText(e));
  }
}
</script>
