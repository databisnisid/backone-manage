<script setup lang="ts">
import { BRAND_FALLBACK } from "~/stores/branding";
const colorMode = useColorMode();
const color = computed(() => (colorMode.value === "dark" ? "#1b1718" : "white"));
const branding = useBrandingStore();

// Non-blocking: the shell paints with fallbacks, then the reactive getters
// below swap in the branded assets — no reload, no bundle write (§V99).
// V162: brand is per tenant, so it is re-read whenever the active backend changes.
const backend = useBackendStore();
watch(() => backend.apiBase, () => branding.ensureInit(), { immediate: true });

const brandTitle = computed(() => branding.title ?? BRAND_FALLBACK);
useHead({
  titleTemplate: (title?: string) => (title ? `${title} · ${brandTitle.value}` : brandTitle.value),
  link: [{ rel: "icon", href: computed(() => branding.favicon) }],
  meta: [
    { charset: "utf-8" },
    { name: "viewport", content: "width=device-width, initial-scale=1" },
    { key: "theme-color", name: "theme-color", content: color },
  ],
});
</script>

<template>
  <UApp>
    <NuxtLayout>
      <NuxtPage />
    </NuxtLayout>
  </UApp>
</template>
