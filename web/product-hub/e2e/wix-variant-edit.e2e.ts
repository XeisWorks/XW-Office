import { expect, test } from "./fixture";
import type { WixEditOperation } from "../src/api/types";

test("reviewed Wix variant edit survives stale revision and durable queued readback", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  const product = {id: "test-product", name: "Cabernet", sku: "XW-TEST", product_type: "physical", row_version: 4, attributes: {}};
  const variants = [
    {id: "v1", sku: "XW-TEST", name: "Standard", active: true, is_default: true, stock_enabled: true, row_version: 1},
    {id: "v2", sku: "XW-TEST-KB", name: "Kleine Besetzung", active: true, is_default: false, stock_enabled: true, row_version: 2},
  ];
  let revision = "1";
  let source = {price_gross: "19.90", weight_grams: "100", variant_visible: true};
  let operation: WixEditOperation | null = null;
  let writes = 0;
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/wix-edit/recheck")) {
      source = {...source, price_gross: "24.9", variant_visible: false};
      operation = {...operation!, state: "confirmed"};
      revision = "3"; variants[1].active = false;
      await route.fulfill({json: operation});
    } else if (path.includes("/variants/") && path.endsWith("/wix-edit")) {
      const target = path.includes("/v2/") ? variants[1] : variants[0];
      if (route.request().method() === "GET") {
        await route.fulfill({json: {
          external_id: "parent", external_variant_id: target.id, sku: target.sku, row_version: operation ? 5 : 4,
          variant_row_version: target.row_version, base_token: revision.repeat(64), revision, catalog_version: "v3",
          values: target.id === "v2" ? source : {price_gross: "10", variant_visible: true}, can_write: true, can_edit_weight: target.id === "v2", can_edit_visibility: target.id === "v2", pending: operation,
        }});
      } else {
        writes++;
        const body = route.request().postDataJSON();
        expect(target.id).toBe("v2");
        expect(body.expected_variant_row_version).toBe(2);
        expect(body.changes).toEqual({price_gross: "24.9", variant_visible: false});
        if (writes === 1) {
          revision = "2"; source = {...source, weight_grams: "150"};
          await route.fulfill({status: 409, json: {detail: "Wix matrix changed"}});
        } else {
          expect(body.base_token).toBe("2".repeat(64));
          operation = {event_id: "job", variant_id: "v2", state: "queued", changes: body.changes};
          await route.fulfill({status: 202, json: operation});
        }
      }
    } else if (path.endsWith("/test-product")) await route.fulfill({json: product});
    else if (path.endsWith("/variants")) await route.fulfill({json: variants});
    else if (path.endsWith("/channels")) await route.fulfill({json: [
      {channel: "wix", entity_type: "product", external_id: "parent"},
      ...variants.map(v => ({channel: "wix", entity_type: "variant", internal_entity_id: v.id, external_id: v.id, external_parent_id: "parent"})),
    ]});
    else if (path.endsWith("/conflicts")) await route.fulfill({json: {total: 0, items: []}});
    else if (path.endsWith("/readiness")) await route.fulfill({json: {wix_ready: true}});
    else await route.fulfill({json: []});
  });
  await page.goto("./products/test-product?tab=variants");
  const editor = page.getByRole("region", {name: "Wix Variantenbearbeitung"});
  await editor.getByLabel("Variante", {exact: true}).selectOption("v1");
  await expect(editor.getByLabel("Wix-Variantensichtbarkeit", {exact: true})).toBeDisabled();
  await expect(editor.getByText("Bei Einzelprodukten gilt", {exact: false})).toBeVisible();
  if (!info.project.name.includes("browserstack-mobile")) {
    await editor.getByLabel("Wix-Variantensichtbarkeit", {exact: true}).locator("..").screenshot({path: info.outputPath("coupled-visibility.png")});
  }
  await editor.getByLabel("Variante", {exact: true}).selectOption("v2");
  const price = editor.getByLabel("Bruttopreis (EUR)", {exact: true});
  const submit = editor.getByRole("button", {name: "Geprüften Variantenauftrag speichern"});
  const review = editor.getByLabel("Änderungen geprüft");
  await expect(price).toHaveValue("19.90");
  await price.fill("24,90");
  await editor.getByLabel("Wix-Variantensichtbarkeit", {exact: true}).selectOption("false");
  await expect(submit).toBeDisabled();
  await review.check();
  await submit.click();
  await expect(editor.getByRole("alert")).toContainText("Wix matrix changed");
  await expect(submit).toBeDisabled();
  await editor.getByRole("button", {name: "Wix-Stand neu laden"}).click();
  await expect(price).toHaveValue("24,90");
  await expect(editor.getByLabel("Versandgewicht (g)", {exact: true})).toHaveValue("150");
  await expect(review).not.toBeChecked();
  await review.check();
  await editor.scrollIntoViewIfNeeded();
  await page.screenshot({path: info.outputPath("variant-review.png"), fullPage: !info.project.name.includes("browserstack-mobile")});
  await submit.click();
  await expect(editor.getByRole("status")).toContainText("Variantenauftrag gespeichert");
  await expect(price).toBeDisabled();
  await page.reload();
  await editor.getByLabel("Variante", {exact: true}).selectOption("v1");
  await expect(editor.getByRole("status")).toContainText("Anderer Wix-Auftrag");
  await expect(price).toHaveValue("10");
  await expect(price).toBeDisabled();
  await editor.getByLabel("Variante", {exact: true}).selectOption("v2");
  await expect(price).toHaveValue("24.9");
  await editor.getByRole("button", {name: "Status prüfen"}).click();
  await expect(editor.getByRole("status")).toContainText("Wix bestätigt");
  await expect(editor.getByLabel("Wix-Variantensichtbarkeit", {exact: true})).toHaveValue("false");
  expect(writes).toBe(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});
