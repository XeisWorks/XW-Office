import { defineConfig } from "@playwright/test";

// No local emulation: the SDK selects the two explicit cloud platforms.
// Static files and API responses are intercepted by e2e/fixture.ts.
export default defineConfig({
  workers: 1,
  testDir: "./e2e",
  testMatch: "**/*.e2e.ts",
  use: { baseURL: "https://product-hub.invalid/app/", serviceWorkers: "block" },
});
