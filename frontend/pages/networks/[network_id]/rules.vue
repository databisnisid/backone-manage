<template>
  <UDashboardPanel id="network-rules">
    <template #header>
      <UDashboardNavbar title="Rules">
        <template #leading>
          <UDashboardSidebarCollapse />
        </template>
        <template #trailing>
          <UButton
            icon="i-lucide-arrow-left"
            label="Back to Network"
            variant="ghost"
            @click="navigateTo(`/networks/${networkId}`)"
          />
        </template>
      </UDashboardNavbar>
    </template>

    <template #body>
      <div class="space-y-4 p-4">
        <div v-if="net" class="rounded-lg border border-default bg-(--ui-bg) p-4">
          <div class="grid grid-cols-2 gap-4 text-sm">
            <div><span class="text-(--ui-text-dimmed)">Network ID:</span> <span class="font-mono">{{ net.network_id }}</span></div>
            <div><span class="text-(--ui-text-dimmed)">Description:</span> {{ net.description || "—" }}</div>
            <div><span class="text-(--ui-text-dimmed)">CIDR:</span> <span class="font-mono">{{ net.ip_allocation || "—" }}</span></div>
            <div><span class="text-(--ui-text-dimmed)">Members:</span> {{ net.member_count }}</div>
          </div>
        </div>
        <div v-if="!canEditRules" class="rounded-lg border border-default bg-(--ui-bg) p-4 text-sm text-(--ui-text-dimmed)">
          Network rules are not enabled for your organization.
        </div>
        <div v-else class="rounded-lg border border-default bg-(--ui-bg) p-4">
          <div v-if="!rules" class="text-sm text-(--ui-text-dimmed)">
            No rule set configured for this network.
          </div>
          <UForm v-else :state="rulesForm" class="space-y-3" @submit="save">
            <!-- Name is not editable: networks/signals.py:39 rewrites
                 NetworkRules.name from the network on every network save. -->
            <div class="flex items-center gap-3">
              <USwitch v-model="rulesForm.is_block_rule" />
              <span class="text-sm">Block traffic</span>
            </div>
            <UFormField label="Rules definition" name="rules_definition">
              <UTextarea
                v-model="rulesForm.rules_definition"
                :rows="18"
                class="w-full font-mono"
              />
            </UFormField>
            <p v-if="rulesError" class="rounded bg-red-50 p-2 text-sm whitespace-pre-wrap text-red-700 dark:bg-red-900/20 dark:text-red-400">{{ rulesError }}</p>
            <div class="flex items-center justify-end gap-3">
              <span v-if="rulesSaved" class="text-sm text-(--ui-text-dimmed)">Saved</span>
              <UButton type="submit" :loading="rulesSaving">Save</UButton>
            </div>
          </UForm>
        </div>
      </div>
    </template>
  </UDashboardPanel>
</template>

<script setup lang="ts">
import type { NetworkDetail, NetworkRules } from "~/types/api";
import { apiErrorText } from "~/utils/api";

const route = useRoute();
const networkId = route.params.network_id as string;

const loggedIn = await requireAuth();
if (!loggedIn) {
  window.location.assign("/");
}

const auth = useAuthStore();
// Hiding is not the enforcement — the API 403s before any lookup (SPEC V61).
const canEditRules = computed(() => !!auth.me?.features.network_rules);
const net = ref<NetworkDetail | null>(null);

const rules = ref<NetworkRules | null>(null);
const rulesForm = reactive({ name: "", rules_definition: "", is_block_rule: false });
const rulesSaving = ref(false);
const rulesError = ref("");
const rulesSaved = ref(false);

// Network summary is a plain org-scoped read, so it loads even when the rules
// feature is off and only the notice shows.
if (loggedIn) {
  net.value = await fetchNetworkDetail(networkId).catch(() => null);
}

if (loggedIn && canEditRules.value) {
  // 404 = no rule set for this network; not an error worth showing.
  rules.value = await fetchNetworkRules(networkId).catch(() => null);
}

// Sync the editor from the loaded row. No error/saved resets here: the pre-flush
// watch would fire after `save` sets them, clearing the confirmation.
watch(
  rules,
  (r) => {
    rulesForm.name = r?.name ?? "";
    rulesForm.rules_definition = r?.rules_definition ?? "";
    rulesForm.is_block_rule = r?.is_block_rule ?? false;
  },
  { immediate: true },
);

async function save() {
  rulesSaving.value = true;
  rulesError.value = "";
  rulesSaved.value = false;
  try {
    rules.value = await updateNetworkRules(networkId, { ...rulesForm });
    rulesSaved.value = true;
  } catch (e: unknown) {
    // The server's Node compile error is the only signal that the rule text is
    // invalid, so show it verbatim.
    rulesError.value = apiErrorText(e);
  } finally {
    rulesSaving.value = false;
  }
}
</script>
