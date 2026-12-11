import tailwindcss from "@tailwindcss/vite";
import { eventHandler, getRequestURL } from "h3";
import { createProxyServer } from "http-proxy";

const DJANGO = "http://127.0.0.1:8008";

function djangoProxy(event: any) {
  const url = getRequestURL(event);
  // pathname alone drops `?query` — /api/app/geocode/ and /ip-loc/ would 400.
  const target = DJANGO + url.pathname + url.search;
  return new Promise<void>((resolve, reject) => {
    const proxy = createProxyServer({
      target,
      changeOrigin: true,
      ignorePath: true,
    });
    proxy.once("error", reject);
    proxy.web(event.node.req, event.node.res, {}, () => {});
    proxy.once("proxyRes", () => {
      resolve();
    });
  });
}

export default defineNuxtConfig({
  compatibilityDate: "2026-09-04",
  ssr: false,
  devtools: false,
  app: {
    baseURL: "/",
  },
  css: ["~/assets/css/main.css"],
  modules: ["@pinia/nuxt", "@nuxt/ui"],
  colorMode: {
    preference: "light",
  },
  runtimeConfig: {
    public: {
      apiBase: "",
      backendServers: "",
      googleMapsApiKey: "",
      mapCenter: "",
      mapZoom: "",
      mapRefreshInterval: "300",
      membersRefreshInterval: "60",
    },
  },
  nitro: {
    devHandlers: [
      { route: "/api", handler: djangoProxy },
      { route: "/accounts", handler: djangoProxy },
      { route: "/two", handler: djangoProxy },
      { route: "/login", handler: djangoProxy },
      { route: "/logout", handler: djangoProxy },
      { route: "/custom", handler: djangoProxy },
      { route: "/documents", handler: djangoProxy },
      { route: "/static", handler: djangoProxy },
    ],
  },
  vite: {
    plugins: [tailwindcss()],
  },
})