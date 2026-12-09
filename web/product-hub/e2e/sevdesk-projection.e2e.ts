import { expect, expectDownload, providerLinksFixture, selectProductTab, test } from "./fixture";

test("sevDesk projection compares and corrects only the reviewed fields", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  let writes = 0;
  let current = { name: "Alter Titel", priceGross: "19.90", taxRate:"20", category:"8", unity:"1" };
  const desired = { name: "Cabernet – Ausgabe für Blechbläser", priceGross: "24.90", taxRate:"10", category:"7", unity:"9" };
  const product = { id: "test-product", name: "Cabernet", sku: "XW-TEST", product_type: "PHYSICAL", row_version: 1, attributes: {} };
  const variant = { id: "variant-1", product_id: product.id, sku: "XW-TEST", name: "Druckausgabe", row_version: 1, attributes: {}, option_values: {} };
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/sevdesk-projection/variant-1")) {
      if (route.request().method() === "POST") {
        writes++;
        expect(route.request().postDataJSON()).toEqual({ source_token: "a".repeat(64), changes: desired });
        current = desired;
        await route.fulfill({ json: { event_id: "job", state: "confirmed", changes: desired } });
      } else await route.fulfill({ json: { variant_id: variant.id, part_id: "104", sku: variant.sku,
        source_token: "a".repeat(64), actual: current, desired, changes: writes ? {} : desired,
        can_write: true, operation: writes ? { event_id: "job", state: "confirmed", changes: desired } : null } });
    } else if (path.endsWith("/usage-review")) await route.fulfill({ json: { coverage: { parts: true, wix_catalog: true, local_references: true, InvoicePos: true, CreditNotePos: true, OrderPos: false }, mapped_excluded: 1, counts: { used: 1, unknown: 1 }, deactivation_allowed: false, limitations: ["stock_movement_history_not_verified"], items: [
      { part_id: "105", sku: "HIST-001", name: "Historischer Artikel", state: "used", reasons: ["document_reference"], references: { InvoicePos: 2, CreditNotePos: 0, OrderPos: 0 }, last_position_date: "2020-01-02", stock: "0", tenant_verified: true },
      { part_id: "106", sku: "ALT-002", name: "Einzelausgabe", state: "unknown", reasons: ["coverage_incomplete"], references: { InvoicePos: 0, CreditNotePos: 0, OrderPos: 0 }, last_position_date: null, stock: "0", tenant_verified: true },
    ] } });
    else if (path.endsWith("/test-product")) await route.fulfill({ json: product });
    else if (path.endsWith("/variants")) await route.fulfill({ json: [variant] });
    else if (path.endsWith("/provider-links")) await route.fulfill({json:providerLinksFixture([{sku:variant.sku,part_id:"104",variant_id:variant.id}],new URL(route.request().url()).searchParams.get("verify_storefront")==="true"?"confirmed_visible":"not_checked")});
    else if (path.endsWith("/channels")) await route.fulfill({ json: [{ id: "wix", channel: "wix", entity_type: "product", external_id: "wix-1", sync_status: "synced" }, { id: "sev", channel: "sevdesk", entity_type: "variant", internal_entity_id: variant.id, external_id: "104", sync_status: "synced" }] });
    else if (path.endsWith("/conflicts")) await route.fulfill({ json: { total: 0, items: [] } });
    else if (path.endsWith("/readiness")) await route.fulfill({ json: { wix_ready: true, sevdesk_ready: true } });
    else await route.fulfill({ json: [] });
  });
  await page.goto("./products/test-product");
  await expect(page.getByRole("button", { name: "Wix-Shop bearbeiten" })).toBeVisible();
  await selectProductTab(page, "channels", /Sync \/ Kan/);
  const links=page.getByRole("region",{name:"Externe Artikel öffnen"});
  await links.getByRole("button",{name:"Shop-Link prüfen"}).click();
  await expect(links.getByRole("link",{name:"Im Shop öffnen"})).toHaveAttribute("href","https://shop.example/product-page/test");
  await expect(links.getByRole("link",{name:"Im Shop öffnen"})).toHaveAttribute("rel","noopener noreferrer");
  await page.getByLabel("Verknüpfte Variante").selectOption(variant.id);
  const panel = page.getByRole("region", { name: "sevDesk Artikelabgleich" });
  await panel.getByRole("button", { name: "Artikel vergleichen" }).click();
  await expect(panel.getByText("Alter Titel")).toBeVisible();
  await expect(panel.getByText(desired.name)).toBeVisible();
  await expect(panel.getByText("Geprüfte Zuordnung · Umsatzsteuer")).toBeVisible();
  await expect(panel.getByText("10 %",{exact:true})).toBeVisible();
  await expect(panel.getByRole("button",{name:"Geprüfte Korrektur ausführen"})).toBeDisabled();
  await panel.getByLabel("Buchhaltungszuordnung geprüft").check();
  await panel.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath("sevdesk-preview.png"), fullPage: !info.project.name.includes("browserstack-mobile") });
  await panel.getByRole("button", { name: "Geprüfte Korrektur ausführen" }).click();
  await expect(panel.getByText("Alle geprüften Felder stimmen überein.")).toBeVisible();
  await expect(panel.getByText("sevDesk bestätigt")).toBeVisible();
  expect(writes).toBe(1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await page.goto("./conflicts");
  const candidates = page.getByRole("region", { name: "Artikel zur Verwendungsprüfung" });
  await candidates.getByRole("button", { name: "Verwendung prüfen" }).click();
  await expect(candidates.getByText("HIST-001 · Historischer Artikel")).toBeVisible();
  await expect(candidates.getByText("Aufträge: nicht vollständig")).toBeVisible();
  await expect(candidates.getByText(/Historische Lagerbewegungen/)).toBeVisible();
  await expect(candidates.locator("small").getByText("Verwendung ungeklärt", {exact: true})).toBeVisible();
  await candidates.screenshot({ path: info.outputPath("sevdesk-candidates.png") });
  await candidates.getByLabel("Prüfstatus").selectOption("unknown");
  await expect(candidates.getByText("HIST-001 · Historischer Artikel")).toHaveCount(0);
  await expectDownload(page, info, () => candidates.getByRole("button", { name: "Prüfliste als CSV exportieren" }).click(), "sevdesk-pruefliste.csv");
});


test("existing article accounting approval is explicit and local only", async ({page}, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  const product = { id: "test-product", name: "Cabernet", sku: "XW-TEST", product_type: "PHYSICAL", row_version: 1, attributes: {} };
  const variant = { id: "variant-1", product_id: product.id, sku: "XW-TEST", name: "Druckausgabe", row_version: 1, attributes: {}, option_values: {} };
  const fields = {taxRate:"20", category:"8", unity:"1", text:"[Noten]"};
  let attempts=0, writes=0, approved=false;
  const preview=()=>({variant_id:variant.id,part_id:"104",sku:variant.sku,source_token:(attempts?"b":"a").repeat(64),actual:{name:"Alter Titel",...(approved?fields:{})},desired:{name:"Cabernet",...(approved?fields:{})},changes:{name:"Cabernet"},accounting_candidate:approved?null:fields,can_write:true,operation:null});
  await page.route("**/api/**", async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/accounting-approval")){
      expect(route.request().postDataJSON()).toEqual({source_token:(attempts?"b":"a").repeat(64),fields});
      attempts++;
      if(attempts===1) await route.fulfill({status:409,json:{detail:"Accounting preview changed; review again"}});
      else {approved=true; await route.fulfill({json:preview()});}
    } else if(path.endsWith("/sevdesk-projection/variant-1")){
      if(route.request().method()==="POST") writes++;
      await route.fulfill({json:preview()});
    } else if(path.endsWith("/test-product")) await route.fulfill({json:product});
    else if(path.endsWith("/variants")) await route.fulfill({json:[variant]});
    else if(path.endsWith("/provider-links")) await route.fulfill({json:providerLinksFixture([{sku:variant.sku,part_id:"104",variant_id:variant.id}])});
    else if(path.endsWith("/channels")) await route.fulfill({json:[{id:"wix",channel:"wix",entity_type:"product",external_id:"wix-1",sync_status:"synced"},{id:"sev",channel:"sevdesk",entity_type:"variant",internal_entity_id:variant.id,external_id:"104",sync_status:"synced"}]});
    else if(path.endsWith("/conflicts")) await route.fulfill({json:{total:0,items:[]}});
    else await route.fulfill({json:[]});
  });
  await page.goto("./products/test-product");
  await selectProductTab(page,"channels",/Sync \/ Kan/);
  await page.getByLabel("Verknüpfte Variante").selectOption(variant.id);
  const panel=page.getByRole("region",{name:"sevDesk Artikelabgleich"});
  await panel.getByRole("button",{name:"Artikel vergleichen"}).click();
  const approve=panel.getByRole("button",{name:"Zuordnung im Hub speichern"});
  const checkbox=panel.getByLabel("Ich bestätige die angezeigten Buchhaltungsdaten.");
  await expect(approve).toBeDisabled();
  await expect(panel.getByText("20 %",{exact:true})).toBeVisible();
  await expect(panel.getByText("ID 8",{exact:true})).toBeVisible();
  await expect(panel.getByText("ID 1",{exact:true})).toBeVisible();
  await checkbox.check();
  await panel.locator(".existing-accounting-review").screenshot({path:info.outputPath("accounting-review.png")});
  await approve.click();
  await expect(panel.getByRole("alert")).toContainText("Accounting preview changed");
  await expect(approve).toBeDisabled();
  await panel.getByRole("button",{name:"Aktuellen Stand neu laden"}).click();
  await checkbox.check();
  await approve.click();
  await expect(approve).toHaveCount(0);
  await expect(panel.getByText("Geprüfte Zuordnung · Umsatzsteuer")).toBeVisible();
  expect(writes).toBe(0);
  expect(attempts).toBe(2);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
