<template>
  <!-- V37: markup comes from `uqr` only; the id is encoded into modules and
       never concatenated into HTML. -->
  <UModal v-model:open="open" :title="label ? `QR — ${label}` : 'Network QR'">
    <template #body>
      <div v-if="networkId" class="flex flex-col items-center gap-4">
        <!-- White surface in both themes: a themed QR can lose scan contrast. -->
        <img
          :src="`data:image/svg+xml,${encodeURIComponent(svg)}`"
          :alt="`QR code for network ${networkId}`"
          class="h-60 w-60 rounded-lg bg-white p-2"
        >
        <div class="flex items-center gap-2">
          <span class="font-mono text-sm">{{ networkId }}</span>
          <UButton
            v-if="canCopy"
            icon="i-lucide-copy"
            size="xs"
            variant="ghost"
            label="Copy"
            @click="copy"
          />
        </div>
        <p v-if="copied" class="text-xs text-(--ui-text-dimmed)">Copied</p>
      </div>
    </template>
  </UModal>
</template>

<script setup lang="ts">
import { renderSVG } from "uqr";

const props = defineProps<{ networkId: string; label?: string }>();
const open = defineModel<boolean>("open", { required: true });

const svg = computed(() => renderSVG(props.networkId, { pixelSize: 5, border: 2 }));

// V38: clipboard needs a secure context; hide the control rather than throw.
const canCopy = navigator.clipboard !== undefined;
const copied = ref(false);
async function copy() {
  await navigator.clipboard.writeText(props.networkId);
  copied.value = true;
  setTimeout(() => (copied.value = false), 1500);
}
</script>
