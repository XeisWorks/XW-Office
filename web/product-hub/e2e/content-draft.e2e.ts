import { expect, test } from "./fixture";

test("Gemini draft can be reviewed and applied atomically", async ({ page }, info) => {
  const product = {
    id: "test-product", name: "Cabernet", sku: "XW-TEST",
    product_type: "PHYSICAL", row_version: 4, attributes: {}, description: "Original",
  };
  let saved = false;
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/generate-content")) {
      expect(url.searchParams.get("provider")).toBe("gemini");
      await route.fulfill({ json: {
        description: "Draft text", bullet_points: ["Draft bullet"],
        model: "test-gemini", provider: "gemini", base_row_version: 4,
      } });
    } else if (url.pathname.endsWith("/content-draft")) {
      expect(route.request().postDataJSON()).toEqual({
        expected_row_version: 4, description: "Reviewed text", bullet_points: ["Reviewed bullet"],
      });
      saved = true;
      await route.fulfill({ json: { ...product, row_version: 5 } });
    } else if (url.pathname.endsWith("/test-product")) {
      await route.fulfill({ json: { ...product, row_version: saved ? 5 : 4 } });
    } else if (url.pathname.endsWith("/conflicts")) {
      await route.fulfill({ json: { total: 0, items: [] } });
    } else if (url.pathname.endsWith("/readiness")) {
      await route.fulfill({ json: { wix_ready: false, b2b_ready: false, print_ready: false, sevdesk_ready: false } });
    } else {
      await route.fulfill({ json: [] });
    }
  });
  await page.goto("./products/test-product");
  const panel = page.getByRole("region", { name: "KI-Textentwurf" });
  await panel.getByLabel("KI-Anbieter").selectOption("gemini");
  await panel.getByRole("button", { name: "Vorschlag erzeugen" }).click();
  await expect(panel.getByLabel("Beschreibung")).toHaveValue("Draft text");
  expect(saved).toBe(false);
  await panel.getByLabel("Beschreibung").fill("Reviewed text");
  await panel.getByLabel("Stichpunkte").fill("Reviewed bullet");
  await panel.getByRole("button", { name: /Text.*bernehmen/ }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath("content-draft.png"), fullPage: !info.project.name.includes("browserstack-mobile") });
  await panel.getByRole("button", { name: /Text.*bernehmen/ }).click();
  await expect(panel.getByLabel("Beschreibung")).toHaveCount(0);
  expect(saved).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});
