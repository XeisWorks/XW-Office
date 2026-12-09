import { expect, test } from "./fixture";

test("Wix-first wizard leaves sevDesk blocked until optional category is chosen", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  let submissions = 0;
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/product-onboarding/options")) {
      await route.fulfill({ json: { sevdesk_categories: [{ id: "7", name: "Noten" }] } });
    } else if (url.pathname.endsWith("/product-onboarding")) {
      submissions += 1;
      const body = route.request().postDataJSON();
      expect(body.sku).toBe("XW-TEST");
      expect(body.sevdesk_category_id).toBe(submissions === 1 ? "" : "7");
      if (submissions === 2) expect(body.resume_product_id).toBe("test-product");
      await route.fulfill({ json: {
        product_id: "test-product", variant_id: "test-variant", sku: "XW-TEST",
        hub_state: submissions === 1 ? "created" : "reused", complete: submissions === 2,
        channels: [
          { channel: "wix", state: submissions === 1 ? "created" : "synced", external_id: "test-wix" },
          { channel: "sevdesk", state: submissions === 1 ? "blocked" : "created",
            message: submissions === 1 ? "Kategorie fehlt" : "" },
        ],
      } });
    } else {
      await route.abort();
    }
  });
  await page.goto("./products/new");
  await page.getByLabel("SKU *").fill("XW-TEST");
  await page.getByLabel("Produktname *").fill("Cabernet");
  await page.getByRole("button", { name: "Weiter" }).click();
  await page.getByLabel("Bruttopreis EUR *").fill("19.90");
  await page.getByRole("button", { name: "Weiter" }).click();
  await page.getByRole("button", { name: "Verborgen in Wix anlegen" }).click();
  await expect(page.getByText("Kategorie fehlt")).toBeVisible();
  await expect(page.locator(".channel-result.failure")).toHaveCount(1);
  await page.screenshot({ path: info.outputPath("onboarding-blocked.png"), fullPage: !info.project.name.includes("browserstack-mobile") });
  await page.getByLabel("sevDesk-Kategorie (optional)").selectOption("7");
  await page.getByRole("button", { name: /Status pr.*fortsetzen/ }).click();
  await expect(page.getByText("Produkt wurde angelegt")).toBeVisible();
  expect(submissions).toBe(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});
