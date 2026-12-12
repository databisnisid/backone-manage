<script setup lang="ts">
import { BRAND_FALLBACK } from "~/stores/branding";
import type { NavigationMenuItem } from "@nuxt/ui";
import { baseKey, useBackendStore } from "~/stores/backend";
import { logoutBackend } from "~/utils/api";

const auth = useAuthStore();
const backend = useBackendStore();
const open = ref(false);
const branding = useBrandingStore();
const colorMode = useColorMode();

/** V127/V162: a reloaded tab knows only the active org, so an unloaded tenant shows its label. */
const sessionItems = computed(() =>
  backend.sessions.map((base) => ({
    label: auth.orgNameFor(base) ? `${auth.orgNameFor(base)} · ${labelFor(base)}` : labelFor(base),
    checked: base === baseKey(backend.apiBase),
    onSelect: () => switchTo(base),
  })),
);

const menuItems = computed(() => [
  [{ type: "label" as const, label: auth.orgName || (auth.isSuperuser ? "Superuser" : "Account") }],
  ...(sessionItems.value.length > 1 ? [sessionItems.value] : []),
  [{
    type: "checkbox" as const,
    label: "Dark mode",
    icon: "i-lucide-moon",
    checked: colorMode.value === "dark",
    onUpdateChecked: (on: boolean) => { colorMode.preference = on ? "dark" : "light"; },
  }],
  [{ label: "Log out", icon: "i-lucide-log-out", onSelect: logout }],
]);

const links = computed(() => {
  const items: NavigationMenuItem[][] = [
    [
      { label: "Dashboard", icon: "i-lucide-house", to: "/", onSelect: () => onSelect() },
      { label: "Members", icon: "i-lucide-users", to: "/members", onSelect: () => onSelect() },
      { label: "Networks", icon: "i-lucide-network", to: "/networks", onSelect: () => onSelect() },
    ],
    // V124: the same permission the backend re-checks; hiding is not enforcement.
    ...(auth.me?.permissions.mqtt_view
      ? [[{ label: "MQTT", icon: "i-lucide-activity", to: "/mqtt", onSelect: () => onSelect() }]]
      : []),
  ];
  if (auth.isSuperuser) {
    items.push([
      { label: "Controllers", icon: "i-lucide-server", to: "/controllers", onSelect: () => onSelect() },
    ]);
  }
  items.push([
    { label: "Settings", icon: "i-lucide-settings", to: "/settings", onSelect: () => onSelect() },
  ]);
  return items;
});

function labelFor(base: string): string {
  const server = backend.servers.find((s) => baseKey(s.url) === base);
  return server?.label ?? base;
}

function onSelect() {
  open.value = false;
}

/** V162: re-point the store, then re-read the new tenant in place — no reload. */
async function switchTo(base: string) {
  const server = backend.servers.find((s) => baseKey(s.url) === base);
  if (!server) return;
  open.value = false;
  backend.select(server.url);
  await Promise.all([auth.fetchMe(), branding.ensureInit()]);
}

/** V163/V128: kill only the named backend's session; the other stays usable. */
async function logout() {
  const base = baseKey(backend.apiBase);
  await logoutBackend(base);
  auth.clearBase(base);
  backend.removeSession(base);
  const remaining = backend.sessions[0];
  const server = remaining ? backend.servers.find((s) => baseKey(s.url) === remaining) : undefined;
  if (server) {
    backend.select(server.url);
    await Promise.all([auth.fetchMe(), branding.ensureInit()]);
    return;
  }
  auth.clear();
  backend.clear();
  window.location.assign("/login/");
}
</script>

<template>
  <UDashboardGroup unit="rem">
    <UDashboardSidebar
      id="backone"
      v-model:open="open"
      collapsible
      resizable
      class="bg-elevated/25"
      :ui="{ footer: 'lg:border-t lg:border-default' }"
    >
      <template #header="{ collapsed }">
        <NuxtLink to="/" class="flex items-center gap-2 px-2 py-1 font-semibold">
          <span class="flex h-7 w-7 shrink-0 items-center justify-center overflow-hidden rounded-md bg-(--ui-elevated)">
            <img :src="branding.logoDashboard" :alt="branding.title ?? BRAND_FALLBACK" class="h-7 w-7 object-contain" />
          </span>
          <span v-if="!collapsed" class="truncate text-sm">{{ branding.title ?? BRAND_FALLBACK }}</span>
        </NuxtLink>
      </template>

      <template #default="{ collapsed }">
        <template v-for="(group, gi) in links" :key="gi">
          <UNavigationMenu :items="group" orientation="vertical" :collapsed="collapsed" tooltip />
          <USeparator v-if="gi < links.length - 1" class="my-2" />
        </template>
      </template>

      <template #footer>
        <UDropdownMenu
          :items="menuItems"
          :content="{ align: 'center' }"
        >
          <UButton
            :label="auth.orgName || (auth.isSuperuser ? 'Superuser' : 'Account')"
            color="neutral"
            variant="ghost"
            block
            trailing-icon="i-lucide-chevrons-up-down"
            class="data-[state=open]:bg-elevated"
          />
        </UDropdownMenu>
      </template>
    </UDashboardSidebar>

    <slot />
  </UDashboardGroup>
</template>