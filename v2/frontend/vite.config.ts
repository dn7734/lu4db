import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const envBasePath = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env?.VITE_BASE_PATH;

export default defineConfig({
  base: envBasePath || "/",
  plugins: [react(), tailwindcss()],
  build: {
    assetsDir: "ui-assets",
    sourcemap: false,
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/assets": "http://127.0.0.1:8000",
      "/maps": "http://127.0.0.1:8000",
    },
  },
});
