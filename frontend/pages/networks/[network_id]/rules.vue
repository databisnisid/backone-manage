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
            label="Back to Networks"
            variant="ghost"
            @click="navigateTo('/networks')"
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
          <UForm v-else :state="rulesForm" class="space-y-4" @submit="save">
            <!-- Name is not editable: networks/signals.py:39 rewrites
                 NetworkRules.name from the network on every network save. -->
            <div class="flex items-center gap-3">
              <USwitch v-model="rulesForm.is_block_rule" />
              <span class="text-sm">Block traffic</span>
            </div>

            <!-- V62: one authority per mode. The switch only changes which
                 editor owns `rules_definition`; nothing is destroyed. -->
            <div class="flex items-center gap-2 rounded bg-(--ui-bg-elevated) p-1 text-sm">
              <button
                v-for="option in modes"
                :key="option.value"
                type="button"
                class="flex-1 rounded px-3 py-1.5"
                :class="rulesForm.mode === option.value ? 'bg-(--ui-bg) shadow-sm' : 'text-(--ui-text-dimmed)'"
                @click="rulesForm.mode = option.value"
              >
                {{ option.label }}
              </button>
            </div>

            <template v-if="rulesForm.mode === 'templated'">
              <div class="flex items-center gap-3">
                <USwitch v-model="config.enabled" />
                <span class="text-sm">Use the template</span>
              </div>
              <p class="text-xs text-(--ui-text-dimmed)">
                Off generates today's default rule set; on with nothing selected drops all traffic.
              </p>

              <UFormField label="Allowed link-layer families" name="layer2">
                <div class="flex flex-wrap gap-4">
                  <label v-for="family in layer2Options" :key="family" class="flex items-center gap-2 text-sm">
                    <UCheckbox
                      :model-value="selected.familyModels.includes(family)"
                      @update:model-value="(on: boolean) => toggle(selected.familyModels, family, on)"
                    />
                    {{ family }}
                  </label>
                </div>
                <p class="mt-1 text-xs text-(--ui-text-dimmed)">
                  Selecting none allows every family; selecting all three is a no-op.
                </p>
              </UFormField>

              <UFormField label="Allowed protocols" name="protocols">
                <div class="flex flex-wrap gap-4">
                  <label v-for="protocol in protocolOptions" :key="protocol" class="flex items-center gap-2 text-sm">
                    <UCheckbox
                      :model-value="selected.protocolModels.includes(protocol)"
                      @update:model-value="(on: boolean) => toggle(selected.protocolModels, protocol, on)"
                    />
                    {{ protocol }}
                  </label>
                </div>
              </UFormField>

              <UFormField label="Extra port accepts" name="ports">
                <div class="space-y-2">
                  <div v-for="(row, index) in config.ports" :key="index" class="flex items-center gap-2">
                    <USelect v-model="row.protocol" :items="['tcp', 'udp']" class="w-24" />
                    <UInput v-model.number="row.port" type="number" min="1" max="65535" class="w-32" />
                    <UButton
                      icon="i-lucide-trash-2"
                      variant="ghost"
                      color="error"
                      @click="config.ports.splice(index, 1)"
                    />
                  </div>
                  <UButton
                    icon="i-lucide-plus"
                    label="Add port"
                    size="sm"
                    variant="soft"
                    @click="config.ports.push({ protocol: 'tcp', port: 8080 })"
                  />
                </div>
              </UFormField>

              <UFormField label="Excluded devices (always reachable)" name="excluded_members">
                <p v-if="!networkMembers.length" class="text-sm text-(--ui-text-dimmed)">
                  This network has no members.
                </p>
                <USelectMenu
                  v-else
                  v-model="selected.memberModels"
                  :items="memberOptions"
                  value-key="value"
                  :filter-fields="['label', 'description']"
                  multiple
                  virtualize
                  placeholder="Search a device…"
                  class="w-full"
                >
                  <template #item-label="{ item }">
                    <span>{{ item.label }}</span>
                    <span class="ml-2 font-mono text-xs text-(--ui-text-dimmed)">{{ item.value }}</span>
                  </template>
                  <template #item-trailing="{ item }">
                    <span v-if="item.disabled" class="text-xs text-(--ui-text-dimmed)">not 10-hex</span>
                  </template>
                </USelectMenu>

              </UFormField>
            </template>

            <template v-else>
              <UFormField label="Rules definition" name="rules_definition">
                <UTextarea
                  v-model="rulesForm.rules_definition"
                  :rows="18"
                  class="w-full font-mono"
                  @blur="scheduleValidation"
                />
              </UFormField>
              <div v-if="cheatsheet" class="rounded border border-default p-3 text-xs">
                <p class="mb-1 font-medium">Cheat sheet</p>
                <p class="text-(--ui-text-dimmed)">
                  Actions:
                  <span v-for="action in cheatsheet.actions" :key="action" class="mr-2 font-mono">{{ action }}</span>
                </p>
                <p class="mt-1 text-(--ui-text-dimmed)">
                  Matches:
                  <span v-for="match in cheatsheet.matches" :key="match.keyword" class="mr-2 font-mono">
                    {{ match.keyword }}({{ match.args }})
                  </span>
                </p>
                <p class="mt-1 text-(--ui-text-dimmed)">
                  Ethertypes: <span class="font-mono">{{ cheatsheet.ethertypes.join(", ") }}</span>
                </p>
                <p class="mt-1 text-(--ui-text-dimmed)">
                  IP protocols: <span class="font-mono">{{ cheatsheet.ip_protocols.join(", ") }}</span>
                </p>
                <p class="mt-1 text-(--ui-text-dimmed)">
                  Clauses: <span class="font-mono">{{ cheatsheet.clauses.join(", ") }}</span>
                </p>
              </div>
            </template>

            <!-- V63: the strip never claims valid on a network error. -->
            <p v-if="validation.state === 'pending'" class="text-xs text-(--ui-text-dimmed)">Checking…</p>
            <p v-else-if="validation.state === 'invalid'" class="rounded bg-red-50 p-2 text-sm whitespace-pre-wrap text-red-700 dark:bg-red-900/20 dark:text-red-400">
              {{ validation.error }}
              <span v-if="validation.line">(line {{ validation.line }}<template v-if="validation.column">, column {{ validation.column }}</template>)</span>
            </p>
            <p v-else-if="validation.state === 'valid'" class="text-xs text-(--ui-text-dimmed)">
              Compiles to {{ validation.count }} entries.
            </p>
            <p v-else-if="validation.state === 'unverified'" class="text-xs text-(--ui-text-dimmed)">
              Could not verify against the controller — Save will check again.
            </p>

            <p v-if="rulesError" class="rounded bg-red-50 p-2 text-sm whitespace-pre-wrap text-red-700 dark:bg-red-900/20 dark:text-red-400">{{ rulesError }}</p>
            <div class="flex items-center justify-end gap-3">
              <span v-if="rulesSaved" class="text-sm text-(--ui-text-dimmed)">Saved</span>
              <UButton v-if="canSaveRules" type="submit" :loading="rulesSaving">Save</UButton>
            </div>
          </UForm>
        </div>
      </div>
    </template>
  </UDashboardPanel>
</template>

<script setup lang="ts">
import type { Member, NetworkDetail, NetworkRules, RuleCheatsheet, RuleMode, TemplateConfig, TemplatePort } from "~/types/api";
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
// V113: the panel still reads on the org flag; only the write needs the
// permission, and it is the server-computed effective answer (V111).
const canSaveRules = computed(() => !!auth.me?.networks.rules_edit);
const net = ref<NetworkDetail | null>(null);

const rules = ref<NetworkRules | null>(null);
const rulesForm = reactive({
  name: "",
  rules_definition: "",
  is_block_rule: false,
  mode: "custom" as RuleMode,
});
const rulesSaving = ref(false);
const rulesError = ref("");
const rulesSaved = ref(false);

const modes = [
  { value: "templated", label: "Templated" },
  { value: "custom", label: "Custom" },
] as const;
const layer2Options = ["ipv4", "ipv6", "arp"] as const;
const protocolOptions = ["ping", "http", "https", "ssh", "dns"] as const;

// `UCheckbox` group models hold arrays; the editor state is one object, so the
// three lists are mirrored here and re-projected on every load/save.
const selected = reactive({
  familyModels: [] as string[],
  protocolModels: [] as string[],
  memberModels: [] as string[],
});
const config = reactive<{ enabled: boolean; ports: TemplatePort[] }>({
  enabled: false,
  ports: [],
});

/** UCheckbox models a boolean; the group state stays flat arrays (V62). */
function toggle(list: string[], value: string, on: boolean) {
  const index = list.indexOf(value);
  if (on && index === -1) list.push(value);
  if (!on && index !== -1) list.splice(index, 1);
}

const networkMembers = ref<Member[]>([]);
const cheatsheet = ref<RuleCheatsheet | null>(null);

// Network summary is a plain org-scoped read, so it loads even when the rules
// feature is off and only the notice shows.
if (loggedIn) {
  net.value = await fetchNetworkDetail(networkId).catch(() => null);
}

if (loggedIn && canEditRules.value) {
  // 404 = no rule set for this network; not an error worth showing.
  rules.value = await fetchNetworkRules(networkId).catch(() => null);
  // V148: the slim unpaged projection carries `network_id`, so the picker sees
  // every member of the network instead of only the first page of the tenant.
  networkMembers.value = (
    await api<Member[]>("/api/app/members/map/").catch(() => [] as Member[])
  ).filter((m: Member) => m.network_id === networkId);
  cheatsheet.value = await fetchRulesCheatsheet().catch(() => null);
}

/**
 * One option per member, computed once per load: hundreds of devices stay
 * searchable because `USelectMenu` filters on these strings (SPEC V62).
 * `disabled` mirrors V65 — the compiler refuses anything but a 10-hex address.
 */
const memberOptions = computed(() =>
  networkMembers.value.map((member) => ({
    value: member.member_id,
    label: member.name || member.member_id,
    description: member.member_id,
    disabled: !/^[0-9a-f]{10}$/.test(member.member_id),
  })),
);

function loadConfig(source: TemplateConfig | null) {
  config.enabled = source?.enabled ?? false;
  config.ports = (source?.ports ?? []).map((row) => ({ ...row }));
  selected.familyModels = [...(source?.layer2 ?? [])];
  selected.protocolModels = [...(source?.protocols ?? [])];
  selected.memberModels = [...(source?.excluded_members ?? [])];
}

function collectConfig(): TemplateConfig {
  return {
    enabled: config.enabled,
    layer2: [...selected.familyModels] as TemplateConfig["layer2"],
    protocols: [...selected.protocolModels] as TemplateConfig["protocols"],
    ports: config.ports
      .filter((row) => Number.isInteger(row.port) && row.port >= 1 && row.port <= 65535)
      .map((row) => ({ protocol: row.protocol, port: row.port })),
    excluded_members: [...selected.memberModels],
  };
}

// Sync the editor from the loaded row. No error/saved resets here: the pre-flush
// watch would fire after `save` sets them, clearing the confirmation.
watch(
  rules,
  (r) => {
    rulesForm.name = r?.name ?? "";
    rulesForm.rules_definition = r?.rules_definition ?? "";
    rulesForm.is_block_rule = r?.is_block_rule ?? false;
    rulesForm.mode = r?.mode ?? "custom";
    loadConfig(r?.template_config ?? null);
  },
  { immediate: true },
);

// -- live validation (V63): debounced, request-token guarded, never mutates --
const validation = reactive({
  state: "idle" as "idle" | "pending" | "valid" | "invalid" | "unverified",
  error: "",
  line: null as number | null,
  column: null as number | null,
  count: 0,
});
let validationToken = 0;
let validationTimer: ReturnType<typeof setTimeout> | null = null;

function scheduleValidation() {
  if (rulesForm.mode !== "custom" || !canEditRules.value) return;
  if (validationTimer) clearTimeout(validationTimer);
  validationTimer = setTimeout(runValidation, 500);
}

async function runValidation() {
  const token = ++validationToken;
  validation.state = "pending";
  validation.error = "";
  try {
    const result = await validateNetworkRules(networkId, {
      mode: "custom",
      is_block_rule: rulesForm.is_block_rule,
      rules_definition: rulesForm.rules_definition,
    });
    if (token !== validationToken) return; // out-of-order answer: drop it
    if (result.ok) {
      validation.state = "valid";
      validation.count = result.count ?? 0;
    } else {
      validation.state = "invalid";
      validation.error = result.error ?? "Rule set does not compile.";
      validation.line = result.line ?? null;
      validation.column = result.column ?? null;
    }
  } catch {
    if (token !== validationToken) return;
    validation.state = "unverified";
  }
}

// Swapping the mode changes what the strip can say about the stored text.
watch(
  () => rulesForm.mode,
  () => {
    validation.state = "idle";
    rulesError.value = "";
    if (rulesForm.mode === "custom") scheduleValidation();
  },
);
watch(
  () => rulesForm.is_block_rule,
  () => {
    validation.state = "idle";
    if (rulesForm.mode === "custom") scheduleValidation();
  },
);
// T45: the strip follows typing, not just blur.
watch(
  () => rulesForm.rules_definition,
  () => {
    validation.state = "idle";
    if (rulesForm.mode === "custom") scheduleValidation();
  },
);

async function save() {
  rulesSaving.value = true;
  rulesError.value = "";
  rulesSaved.value = false;
  try {
    rules.value = await updateNetworkRules(networkId, {
      name: rulesForm.name,
      rules_definition: rulesForm.rules_definition,
      is_block_rule: rulesForm.is_block_rule,
      mode: rulesForm.mode,
      template_config: collectConfig(),
    });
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
