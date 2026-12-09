import { expect, providerLinksFixture, test } from "./fixture";

test("Wix-first wizard queues an immutable job, restores it and retries only after review", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  let submissions = 0;
  let retries = 0;
  let phase = "queued";
  const job = () => ({
    event_id: "test-job", product_id: "test-product", variant_id: "test-variant",
    sku: "XW-TEST", title: "Cabernet", hub_state: phase, complete: phase === "complete",
    channels: [
      { channel: "wix", state: phase === "complete" || phase === "needs_review" ? "synced" : "queued" },
      { channel: "sevdesk", state: phase === "complete" ? "created" : "blocked", review_fields: phase==="needs_review"?["priceGross","taxRate"]:[] },
    ],
  });
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/product-onboarding/options")) {
      await route.fulfill({ json: { sevdesk_categories: [{ id: "7", name: "Noten" }] } });
    } else if (url.pathname.endsWith("/onboarding-jobs") && route.request().method() === "POST") {
      submissions += 1;
      const body = route.request().postDataJSON();
      expect(body.sku).toBe("XW-TEST");
      expect(body.sevdesk_category_id).toBe("7");
      await route.fulfill({ status: 202, json: job() });
    } else if (url.pathname.endsWith("/onboarding-jobs/test-job/retry")) {
      expect(route.request().postDataJSON()).toEqual({ reviewed: true });
      retries += 1; phase = "complete";
      await route.fulfill({ status: 202, json: job() });
    } else if (url.pathname.endsWith("/provider-links")) {
      expect(url.searchParams.get("variant_id")).toBe("test-variant");
      await route.fulfill({json:providerLinksFixture(phase==="complete"?[{sku:"XW-TEST",part_id:"104",variant_id:"test-variant"}]:[], url.searchParams.get("verify_storefront")==="true"?"hidden":"not_checked")});
    } else if (url.pathname.endsWith("/onboarding-jobs/test-job")) {
      await route.fulfill({ json: job() });
    } else if (url.pathname.endsWith("/onboarding-jobs")) {
      await route.fulfill({ json: [job()] });
    } else await route.abort();
  });
  await page.goto("./products/new");
  await page.getByLabel("SKU *").fill("XW-TEST");
  await page.getByLabel("Produktname *").fill("Cabernet");
  await page.getByRole("button", { name: "Weiter" }).click();
  await page.getByLabel("Bruttopreis EUR *").fill("19.90");
  await expect(page.getByRole("button", { name: "Weiter" })).toBeDisabled();
  await page.getByLabel("sevDesk-Kategorie *").selectOption("7");
  await page.getByRole("button", { name: "Weiter" }).click();
  await page.getByRole("button", { name: "Anlageauftrag speichern" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Auftrag gespeichert" })).toBeVisible();
  await expect(page.getByText("Wartet auf Wix")).toBeVisible();
  await page.screenshot({ path: info.outputPath("onboarding-queued.png"), fullPage: !info.project.name.includes("browserstack-mobile") });
  await page.getByRole("link", { name: "Alle Anlageaufträge" }).click();
  await expect(page.getByText("XW-TEST · Cabernet")).toBeVisible();
  await page.getByRole("link", { name: "Auftrag öffnen" }).click();
  phase = "needs_review";
  await page.reload();
  await expect(page.getByRole("status").filter({ hasText: "Prüfung erforderlich" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Geprüften Auftrag fortsetzen" })).toBeDisabled();
  await expect(page.getByText("Zu prüfen: Bruttopreis, Umsatzsteuer")).toBeVisible();
  await expect(page.getByText("Prüfung ausstehend")).toBeVisible();
  await expect(page.getByRole("link",{name:"Zum sevDesk-Artikelabgleich"})).toHaveAttribute("href",/tab=channels/);
  await page.getByLabel("Ich habe den externen Stand geprüft.").check();
  await page.getByRole("button", { name: "Geprüften Auftrag fortsetzen" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Anlage bestätigt" })).toBeVisible();
  const links=page.getByRole("region",{name:"Externe Artikel öffnen"});
  await expect(links.getByRole("link",{name:"Wix-Produkteditor öffnen"})).toHaveAttribute("href",/wix-stores\/products\/product\/00000000-0000-0000-0000-000000000002$/);
  await expect(links.getByRole("link",{name:"sevDesk öffnen"})).toHaveAttribute("href","https://my.sevdesk.de/");
  await links.getByRole("button",{name:"Shop-Link prüfen"}).click();
  await expect(links.getByText("Wix bestätigt: Produkt verborgen.")).toBeVisible();
  await expect(links.getByRole("link",{name:"Im Shop öffnen"})).toHaveCount(0);
  await links.screenshot({path:info.outputPath("provider-links.png")});
  expect(submissions).toBe(1); expect(retries).toBe(1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});

for (const productType of ["physical", "digital"]) test(`variant wizard submits the parent-bound ${productType} job instead of a synchronous provider write`, async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  const parent = "parent-test";
  let submitted = 0;
  const job = { event_id: "variant-job", product_id: parent, variant_id: "new-variant", sku: "XW-SMALL",
    title: "Kleine Besetzung", hub_state: "queued", complete: false, digital_file_pending: productType === "digital",
    channels: [{ channel: "wix", state: "queued" }, { channel: "sevdesk", state: "blocked" }] };
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/product-onboarding/options")) await route.fulfill({ json: { sevdesk_categories: [{ id: "7", name: "Noten" }] } });
    else if (path.endsWith(`/products/${parent}`)) await route.fulfill({ json: { id: parent, name: "Cabernet", product_type: productType, attributes: {} } });
    else if (path.endsWith(`/products/${parent}/variants`)) await route.fulfill({ json: [{ id: "existing", option_values: { Besetzung: "Gross" }, weight_grams: "100" }] });
    else if (path.endsWith(`/products/${parent}/variant-onboarding-jobs`)) {
      submitted++;
      expect(route.request().postDataJSON()).toMatchObject({ sku: "XW-SMALL", option_name: "Besetzung", existing_default_option_value: "Gross", price_gross: "12.90", sevdesk_category_id: "7" });
      if (productType === "digital") expect(route.request().postDataJSON().weight_grams).toBeUndefined();
      await route.fulfill({ status: 202, json: job });
    } else if (path.endsWith("/onboarding-jobs/variant-job")) await route.fulfill({ json: job });
    else if (path.endsWith("/assets")) await route.fulfill({json: []});
    else await route.abort();
  });
  await page.goto(`./products/${parent}/variants/new`);
  await page.getByLabel("Neue SKU *").fill("XW-SMALL");
  await page.getByLabel("Bruttopreis EUR *").fill("12.90");
  await page.getByLabel("sevDesk-Kategorie *").selectOption("7");
  if (productType === "digital") {
    await expect(page.getByLabel("Gewicht in Gramm")).toHaveCount(0);
    await expect(page.getByText("Digital · zunächst verborgen")).toBeVisible();
    await page.locator('[aria-label="Digitale Verkaufsfreigabe"]').screenshot({path: info.outputPath("digital-variant.png")});
  }
  await page.getByRole("button", { name: "Variantenauftrag speichern" }).click();
  await expect(page.getByText("XW-SMALL · Kleine Besetzung")).toBeVisible();
  if (productType === "digital") {
    await expect(page.getByRole("region",{name:"Verkaufsdatei vor Wix-Anlage"})).toBeVisible();
    await expect(page.getByRole("button",{name:"Private Verkaufs-PDF zuordnen"})).toBeDisabled();
  } else await expect(page.getByText("Wartet auf Wix")).toBeVisible();
  expect(submitted).toBe(1);
});

test("digital job requires reviewed private PDF before provider creation", async ({page},info) => {
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  let attached=false;
  const job={event_id:"digital-first",product_id:"draft-product",variant_id:"draft-variant",sku:"XW-PDF",title:"Digitale Ausgabe",hub_state:"needs_review",complete:false,digital_file_pending:true,channels:[{channel:"wix",state:"blocked"},{channel:"sevdesk",state:"blocked"}]};
  const asset={id:"asset",role:"SALES_PDF",variant_id:"draft-variant",original_filename:"sales.pdf"};
  await page.route("**/api/**",async route=>{
    const p=new URL(route.request().url()).pathname;
    if(p.endsWith("/onboarding-jobs/digital-first"))await route.fulfill({json:job});
    else if(p.endsWith("/assets/onedrive")){
      expect(route.request().postDataJSON()).toEqual({role:"SALES_PDF",variant_id:"draft-variant",drive_id:"drive",item_id:"item",expected_etag:"version"});
      attached=true;await route.fulfill({json:asset});
    }else if(p.endsWith("/assets"))await route.fulfill({json:attached?[asset]:[]});
    else if(p.endsWith("/onedrive/children"))await route.fulfill({json:[{drive_id:"drive",item_id:"item",name:"sales.pdf",etag:"version",size:1234,is_folder:false}]});
    else await route.abort();
  });
  await page.goto("./onboarding-jobs/digital-first");
  const region=page.getByRole("region",{name:"Verkaufsdatei vor Wix-Anlage"});
  await region.getByRole("button",{name:"OneDrive öffnen"}).click();
  await region.getByRole("button",{name:"Auswählen: sales.pdf"}).click();
  await expect(region.getByRole("button",{name:"Private Verkaufs-PDF zuordnen"})).toBeDisabled();
  await region.getByRole("checkbox").check();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
  await region.screenshot({path:info.outputPath("digital-first.png")});
  await region.getByRole("button",{name:"Private Verkaufs-PDF zuordnen"}).click();
  await expect(region.getByText("Private Datei zugeordnet: sales.pdf")).toBeVisible();
  expect(attached).toBe(true);
});
