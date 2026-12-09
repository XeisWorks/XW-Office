import { expect, selectProductTab, test } from "./fixture";

test("Wix-only import accepts a parent with missing SKU and imports the entire product", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  let imported = false;
  await page.route("**/api/**", async (route) => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname.endsWith("/wix-only/import")) {
      expect(route.request().postDataJSON()).toMatchObject({ external_id: "parent-1", sku: "" });
      imported = true;
      await route.fulfill({ json: { product_id: "local-1", product_name: "Cabernet", sku: "internal-only" } });
    } else if (pathname.endsWith("/wix-only")) {
      await route.fulfill({ json: {
        total_products: imported ? 0 : 1, total_variants: imported ? 0 : 2,
        deferred_items: 0, ignored_items: 0,
        items: imported ? [] : [{
          external_id: "parent-1", name: "Cabernet", sku: "", parent_mapped: false, disposition: "active",
          variants: [
            { external_id: "v1", name: "Gross", sku: "XW-001", disposition: "active" },
            { external_id: "v2", name: "Klein", sku: "", disposition: "active" },
          ],
        }],
      } });
    } else await route.abort();
  });
  await page.goto("./conflicts/reconciliation/wix-only");
  await expect(page.getByRole("heading", { name: "Cabernet" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await page.screenshot({ path: info.outputPath("catalog-import.png"), fullPage: !info.project.name.includes("browserstack-mobile") });
  page.on("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: /Gesamtes Produkt.*bernehmen/ }).click();
  await expect(page.getByText(/wurde in den Hub.*bernommen/)).toBeVisible();
  expect(imported).toBe(true);
});

test("Wix media gallery shows video and image without publishing unknown media", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  await page.route("https://example.invalid/**", (route) => route.fulfill({
    contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="200"><rect width="160" height="200" fill="#e1bf76"/><text x="20" y="90">NOTEN</text></svg>',
  }));
  const product = { id: "test-product", name: "Cabernet", sku: "XW-TEST", product_type: "PHYSICAL", row_version: 1, attributes: {} };
  const asset = { storage_kind: "WIX_MEDIA", source_channel: "wix", health_status: "unknown", source_url: null };
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/test-product")) await route.fulfill({ json: product });
    else if (path.endsWith("/assets")) await route.fulfill({ json: [
      { ...asset, id: "video", role: "VIDEO", sort_order: 1, uri: "https://example.invalid/video.mp4" },
      { ...asset, id: "image", role: "COVER", sort_order: 0, uri: "https://example.invalid/cover.svg" },
      { ...asset, id: "missing", role: "OTHER", sort_order: 2, uri: "" },
    ] });
    else if (path.endsWith("/conflicts")) await route.fulfill({ json: { total: 0, items: [] } });
    else if (path.endsWith("/readiness")) await route.fulfill({ json: { wix_ready: false, b2b_ready: false, print_ready: false, sevdesk_ready: false } });
    else await route.fulfill({ json: [] });
  });
  await page.goto("./products/test-product");
  await selectProductTab(page, "assets", "Assets / Print");
  const gallery = page.getByRole("region", { name: "Wix-Galerie" });
  await expect(gallery.getByRole("img", { name: "Hauptbild" })).toBeVisible();
  await expect(gallery.locator("video")).toHaveAttribute("controls", "");
  await expect(gallery.getByText("3. Unbekanntes Medium")).toBeVisible();
  await expect(gallery.getByText(/Keine aktuelle Vorschau/)).toBeVisible();
  await gallery.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await page.screenshot({ path: info.outputPath("wix-gallery.png"), fullPage: !info.project.name.includes("browserstack-mobile") });
});
