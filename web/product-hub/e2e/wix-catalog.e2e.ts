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
          external_id: "parent-1", name: "Cabernet", sku: "", parent_mapped: false, import_eligible:true, import_blocker:"", disposition: "active",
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

test("batch import selects only eligible parents and displays partial results", async ({page}, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  let imported = false;
  const parent = (id:string,name:string,eligible:boolean) => ({external_id:id,name,sku:id,parent_mapped:false,import_eligible:eligible,import_blocker:eligible?"":"Vorhandene Hub-SKU zuerst zuordnen.",disposition:"active",variants:[]});
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/import-batch")) {
      expect(route.request().postDataJSON()).toEqual({external_ids:["p1","p2"]});
      imported = true;
      await route.fulfill({json:[
        {external_id:"p1",state:"available",product_id:"synthetic",product_name:"Cabernet",sku:"p1",reason:""},
        {external_id:"p2",state:"unavailable",product_id:null,product_name:"",sku:"",reason:"Wix-Detail nicht verfügbar"},
      ]});
    } else if (path.endsWith("/wix-only")) {
      const items = [parent("p1","Cabernet",true),parent("p2","Neue Ausgabe",true),parent("p3","Historische Ausgabe",false)].filter(item=>!imported||item.external_id!=="p1");
      await route.fulfill({json:{items,total_products:items.length,total_variants:0,deferred_items:0,ignored_items:0}});
    } else await route.abort();
  });
  await page.goto("./conflicts/reconciliation/wix-only");
  await page.getByRole("button",{name:"Geeignete auswählen"}).click();
  await expect(page.getByRole("checkbox",{name:"Cabernet auswählen"})).toBeChecked();
  await expect(page.getByRole("checkbox",{name:"Neue Ausgabe auswählen"})).toBeChecked();
  await expect(page.getByRole("checkbox",{name:"Historische Ausgabe auswählen"})).toHaveCount(0);
  await expect(page.getByRole("button",{name:"Auswahl übernehmen (2)"})).toBeEnabled();
  page.on("dialog",dialog=>dialog.accept());
  await page.getByRole("button",{name:"Auswahl übernehmen (2)"}).click();
  const results = page.getByRole("region",{name:"Import-Ergebnis"});
  await expect(results.getByText("1 verfügbar · 1 prüfen")).toBeVisible();
  await expect(results.getByRole("link",{name:/Im Hub verfügbar/})).toHaveAttribute("href","/app/products/synthetic");
  await expect(results.getByText(/Wix-Detail nicht verfügbar/)).toBeVisible();
  await expect(page.getByRole("checkbox",{name:"Neue Ausgabe auswählen"})).not.toBeChecked();
  await expect(page.getByRole("checkbox",{name:"Cabernet auswählen"})).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
  await results.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("wix-batch.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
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


test("additive Wix variant import preserves existing parent", async ({page}, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  let imported = false;
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/wix-only/import")) {
      expect(route.request().postDataJSON()).toMatchObject({external_id:"p1",sku:""});
      imported = true;
      await route.fulfill({json:{product_id:"existing",product_name:"Cabernet",sku:"XW-001"}});
    } else if (path.endsWith("/wix-only")) {
      await route.fulfill({json:{items: imported ? [] : [{
        external_id:"p1",name:"Cabernet",sku:"",parent_mapped:true,import_eligible:true,
        import_blocker:"",disposition:"active",variants:[{external_id:"v2",name:"Kleine Besetzung",sku:"XW-002",disposition:"active"}]
      }],total_products:imported?0:1,total_variants:imported?0:1,deferred_items:0,ignored_items:0}});
    } else await route.abort();
  });
  await page.goto("./conflicts/reconciliation/wix-only");
  await expect(page.getByText("Bereits im Hub verknüpft")).toBeVisible();
  await expect(page.getByText("XW-002")).toBeVisible();
  await expect(page.getByRole("checkbox",{name:"Cabernet auswählen"})).toBeEnabled();
  await page.getByRole("button",{name:"Fehlende Varianten übernehmen"}).scrollIntoViewIfNeeded();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
  await page.screenshot({path:info.outputPath("wix-variant-extension.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  page.on("dialog",dialog=>{expect(dialog.message()).toContain("Nur fehlende Varianten");void dialog.accept();});
  await page.getByRole("button",{name:"Fehlende Varianten übernehmen"}).click();
  await expect(page.getByRole("status")).toContainText("Fehlende Varianten von Cabernet wurden ergänzt");
  expect(imported).toBe(true);
});
