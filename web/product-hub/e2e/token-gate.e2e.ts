import { expect, test } from "@playwright/test";

test("token gate renders without live credentials or production API calls", async ({ page }) => {
  await page.route((url) => url.pathname.startsWith("/api/"), (route) => route.abort());
  await page.goto("./", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: "XW Product Hub" })).toBeVisible();
  const token = page.getByPlaceholder("Bearer-Token");
  const signIn = page.getByRole("button", { name: "Anmelden" });
  await expect(token).toBeVisible();
  await expect(signIn).toBeDisabled();
  await token.fill("synthetic-test-only");
  await expect(signIn).toBeEnabled();
  const fits = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
  expect(fits).toBe(true);
});
