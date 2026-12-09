import { expect, test } from "./fixture";

test("reviewed Wix editor preserves only intended fields when source changes", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  let source = { name: "Cabernet", description: "Old text", visible: false };
  let revision = "1";
  let writes = 0;
  let confirmed = false;
  const product = { id: "test-product", name: "Cabernet", sku: "XW-TEST", product_type: "PHYSICAL", row_version: 4, attributes: {} };
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/wix-edit") && route.request().method() === "GET") {
      await route.fulfill({ json: {
        external_id: "wix-1", row_version: confirmed ? 5 : 4, base_token: revision.repeat(64),
        revision, catalog_version: "v3", values: source, can_write: true,
        pending: confirmed ? { event_id: "job", state: "confirmed" } : null,
      } });
    } else if (path.endsWith("/wix-edit")) {
      writes += 1;
      const body = route.request().postDataJSON();
      expect(body.changes).toEqual({ name: "Reviewed title" });
      if (writes === 1) {
        revision = "2"; source = { ...source, description: "Changed in Wix" };
        await route.fulfill({ status: 409, json: { detail: "Wix changed" } });
      } else {
        expect(body.base_token).toBe("2".repeat(64));
        source = { ...source, name: "Reviewed title" }; revision = "3"; confirmed = true;
        await route.fulfill({ json: { event_id: "job", state: "confirmed" } });
      }
    } else if (path.endsWith("/test-product")) await route.fulfill({ json: { ...product, name: confirmed ? source.name : product.name } });
    else if (path.endsWith("/channels")) await route.fulfill({ json: [{ channel: "wix", entity_type: "product", external_id: "wix-1" }] });
    else if (path.endsWith("/conflicts")) await route.fulfill({ json: { total: 0, items: [] } });
    else if (path.endsWith("/readiness")) await route.fulfill({ json: { wix_ready: true, b2b_ready: false, print_ready: false, sevdesk_ready: false } });
    else await route.fulfill({ json: [] });
  });
  await page.goto("./products/test-product");
  await page.getByRole("button", { name: "Wix-Shop bearbeiten" }).click();
  const editor = page.getByRole("region", { name: "Wix Shop-Editor" });
  await editor.getByLabel("Wix-Name").fill("Reviewed title");
  await editor.getByRole("button", { name: /Gepr.*nach Wix senden/ }).click();
  await expect(editor.getByRole("alert")).toHaveText("Wix changed");
  await expect(editor.getByRole("button", { name: /Gepr.*nach Wix senden/ })).toBeDisabled();
  await editor.getByRole("button", { name: "Wix-Stand neu laden" }).click();
  await expect(editor.getByLabel("Wix-Name")).toHaveValue("Reviewed title");
  await expect(editor.getByLabel("Wix-Beschreibung")).toHaveValue("Changed in Wix");
  await editor.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath("wix-edit-review.png"), fullPage: !info.project.name.includes("browserstack-mobile") });
  await editor.getByRole("button", { name: /Gepr.*nach Wix senden/ }).click();
  await expect(editor.getByRole("status")).toContainText(/Wix best/);
  expect(writes).toBe(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});
