export default defineAppConfig({
  ui: {
    colors: {
      primary: "green",
      neutral: "zinc",
    },
    // Nuxt UI defaults shrink-wrap text controls (`inline-flex` root), so a
    // field never fills its form column. Fill the parent; call sites that want
    // narrow controls still pass `max-w-sm` / `w-64`.
    input: { slots: { root: "w-full" } },
    textarea: { slots: { root: "w-full" } },
    select: { slots: { base: "w-full" } },
    modal: {
      variants: {
        fullscreen: {
          false: {
            // 512px (max-w-lg) -> 768px from the `sm` breakpoint up.
            content:
              "w-[calc(100vw-2rem)] max-w-[calc(100vw-2rem)] sm:max-w-3xl rounded-lg shadow-lg ring ring-default",
          },
        },
      },
    },
  },
});
