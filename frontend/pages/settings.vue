<template>
  <UDashboardPanel id="settings">
    <template #header>
      <UDashboardNavbar title="Settings">
        <template #leading>
          <UDashboardSidebarCollapse />
        </template>
      </UDashboardNavbar>
    </template>

    <template #body>
      <div class="flex gap-6 p-4">
        <nav class="w-48 shrink-0 space-y-1">
          <NuxtLink
            v-for="item in navItems"
            :key="item.to"
            :to="item.to"
            class="flex items-center gap-2 rounded-md px-3 py-2 text-sm transition-colors hover:bg-(--ui-bg-elevated)"
            active-class="bg-(--ui-bg-elevated) font-medium text-(--ui-text-highlighted)"
          >
            <UIcon :name="item.icon" class="size-4" />
            {{ item.label }}
          </NuxtLink>
        </nav>
        <div class="min-w-0 flex-1">
          <NuxtPage />
        </div>
      </div>
    </template>
  </UDashboardPanel>
</template>

<script setup lang="ts">
const auth = useAuthStore();
const loggedIn = await requireAuth();
if (!loggedIn) {
  window.location.assign("/");
}

const navItems = computed(() => {
  const features = auth.me?.features;
  const items: { label: string; icon: string; to: string }[] = [];
  if (features?.webfilter) {
    items.push({ label: "WebFilters", icon: "i-lucide-shield", to: "/settings/webfilters" });
  }
  if (features?.is_nms) {
    items.push(
      { label: "Monitor Rules", icon: "i-lucide-activity", to: "/settings/monitor" },
      { label: "Monitor Items", icon: "i-lucide-list", to: "/settings/monitor-items" },
      { label: "Monitor History", icon: "i-lucide-history", to: "/settings/monitor-history" },
      { label: "Operational Time", icon: "i-lucide-clock", to: "/settings/operational-time" },
    );
  }
  items.push({ label: "Access History", icon: "i-lucide-history", to: "/settings/access" });
  if (auth.isSuperuser) {
    items.push(
      { label: "Zabbix", icon: "i-lucide-bar-chart", to: "/settings/zabbix" },
      { label: "Licenses", icon: "i-lucide-key", to: "/settings/licenses" },
      { label: "Features", icon: "i-lucide-sliders", to: "/settings/features" },
      { label: "Devices", icon: "i-lucide-smartphone", to: "/settings/devices" },
      { label: "Organizations", icon: "i-lucide-building-2", to: "/settings/organizations" },
      { label: "Group Organizations", icon: "i-lucide-network", to: "/settings/group-organizations" },
      { label: "Branding", icon: "i-lucide-palette", to: "/settings/branding" },
    );
  }
  return items;
});
</script>
