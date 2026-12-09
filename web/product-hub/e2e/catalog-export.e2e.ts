import { expect, expectDownload, test } from "./fixture";

test("catalog export uses selected products and exact ordered columns", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  let previewBody: Record<string, unknown> | null = null;
  let savedProfile: {name: string; version: string; spec: unknown} | null = null;
  const fields = { sku: "SKU", title: "Titel", isbn: "ISBN", options: "Optionen", price: "Preis", currency: "Währung", price_basis: "Preisbasis", cover_url: "Cover-Link" };
  const product = {id:"e64d2cf0-bf57-42e1-96ae-547c935428bf", display_sku:"0012", name:"Cabernet", catalog_membership:"parent_linked", brand_name:null, category:null, variant_count:1, price_gross_min:"19.90", price_gross_max:"19.90", status:"live", active:true, variants:[]};
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/catalog-export/options")) await route.fulfill({json:{fields, price_lists:[{code:"B2B_EUR",name:"Händler",currency:"EUR"},{code:"RETAIL_EUR",name:"Retail",currency:"EUR"}]}});
    else if (path.endsWith("/catalog-export/profiles")) {
      if (route.request().method() === "PUT") {
        const body = route.request().postDataJSON();
        savedProfile = {name: body.name, version: "1", spec: body.spec};
        await route.fulfill({json:savedProfile});
      } else await route.fulfill({json: savedProfile ? [savedProfile] : []});
    }
    else if (path.endsWith("/catalog-export/preview")) {
      previewBody = route.request().postDataJSON();
      const body = previewBody as {selected_ids: string[]; columns: {field:string;label:string}[]; price_list:string; format:string};
      expect(body.selected_ids).toEqual([product.id]);
      if (body.format === "zip") expect(body.price_list).toBe("RETAIL_EUR");
      else {expect(body.price_list).toBe("B2B_EUR");expect(body.columns[0]).toEqual({field:"title",label:"Werktitel"});}
      await route.fulfill({json:{headers:body.columns.map(c=>c.label),rows:[body.columns.map(c=>c.field==="title"?"Cabernet":c.field==="sku"?"0012":"")],row_count:1,warnings:body.format==="zip"?{missing_approved_sample:1}:{missing_or_ambiguous_price:1},asset_count:body.format==="zip"?1:0,token:"a".repeat(64)}});
    } else if (path.endsWith("/catalog-export/download")) {
      expect(route.request().postDataJSON()).toEqual({request:previewBody,preview_token:"a".repeat(64)});
      await route.fulfill({body:"synthetic",headers:{"Content-Type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}});
    } else if (path.endsWith("/products")) await route.fulfill({json:{items:[product],total:1,limit:2000,offset:0}});
    else await route.fulfill({json:[]});
  });
  await page.goto("./products");
  await page.getByLabel("0012 auswählen").check();
  await page.getByRole("button", {name:"Exportieren (1)"}).click();
  await expect(page.getByLabel("Auswahl")).toHaveValue("selected");
  const columnToggle = page.getByRole("button", {name:/Spalten (bearbeiten|einklappen)/});
  if (await columnToggle.getAttribute("aria-expanded") === "false") await columnToggle.click();
  await page.getByLabel("Spaltenname title").fill("Werktitel");
  await page.getByRole("button", {name:"title nach oben"}).click();
  await columnToggle.click();
  await expect(page.getByLabel("Spaltenname title")).toBeHidden();
  await page.getByLabel("Eigener Profilname").fill("Verlag Test");
  await page.getByRole("button", {name:"Profil speichern"}).click();
  await expect(page.getByLabel("Exportprofil")).toHaveValue("Verlag Test");
  await page.getByRole("button", {name:"Vorschau erstellen"}).click();
  await expect(page.getByText("1 Exportzeilen · 1 Vorschauzeilen")).toBeVisible();
  await expect(page.getByText(/Keine eindeutigen Preise/)).toBeVisible();
  await page.getByRole("region", {name:"Exportvorschau"}).scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("catalog-export.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await expectDownload(page, info, () => page.getByRole("button", {name:"Datei herunterladen"}).click(), "xw-katalog.xlsx");
  await expect(page.getByText("1 Zeilen exportiert.")).toBeVisible();
  await columnToggle.click();
  await page.getByLabel("Spaltenname title").fill("Other title");
  await expect(page.getByRole("button", {name:"Datei herunterladen"})).toHaveCount(0);
  await page.getByLabel("Spaltenname title").press("Tab");
  await columnToggle.click();
  await page.getByLabel("Exportprofil").selectOption("Marketingpaket");
  await page.getByRole("button", {name:"Vorschau erstellen"}).click();
  await expect(page.getByText(/1 freigegebene Bilder/)).toBeVisible();
  await expect(page.getByText(/Freigegebene Beispielseiten-Datei fehlt/)).toBeVisible();
  await expectDownload(page, info, () => page.getByRole("button", {name:"Datei herunterladen"}).click(), "xw-katalog.zip");
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
  await page.goto(`./products/export?product_id=${product.id}`);
  await expect(page.getByLabel("Auswahl")).toHaveValue("selected");
  if (await columnToggle.getAttribute("aria-expanded") === "true") await columnToggle.click();
  await page.getByLabel("Exportprofil").selectOption("Marketingpaket");
  await page.getByRole("button", {name:"Vorschau erstellen"}).click();
  await expect(page.getByText(/1 freigegebene Bilder/)).toBeVisible();
});
