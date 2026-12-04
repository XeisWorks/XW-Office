import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  workers: 1,
  testDir: "./e2e",
  testMatch: "**/*.e2e.ts",
  use: { baseURL: "http://127.0.0.1:4173/app/", trace: "retain-on-failure" },
  projects: [
    { name: "windows-chromium", use: { ...devices["Desktop Chrome"] } },
    { name: "android-chrome-emulation", use: { ...devices["Pixel 7"] } },
  ],
  webServer: {
    command: "npm run build && npm run preview -- --host 127.0.0.1 --port 4173 --strictPort",
    url: "http://127.0.0.1:4173/app/",
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
