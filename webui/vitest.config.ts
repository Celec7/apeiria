import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";
export default defineConfig({
  plugins: [vue()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  test: {
    server: { deps: { inline: ["@material/material-color-utilities"] } },
    environment: "jsdom",
    env: { TZ: "Asia/Shanghai" },
    setupFiles: ["./src/shared/test/browser.ts"],
    include: ["src/**/*.test.ts"],
  },
});
