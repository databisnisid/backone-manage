<script setup lang="ts">

const colorMode = useColorMode();
const color = computed(() => (colorMode.value === "dark" ? "#1b1718" : "white"));

useHead({
  link: [{ rel: "icon", type: "image/svg+xml", href: "/images/backone-logo.svg" }],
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