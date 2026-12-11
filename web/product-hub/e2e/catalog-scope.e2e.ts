import { expect, test } from "./fixture";

test("Wix catalogue is default and internal scope is handed to export without stale selections", async ({page},info)=>{
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  const linked={id:"5ed5e026-046b-4d80-b954-567a693d0a6f",display_sku:"XW-001",name:"Cabernet",catalog_membership:"parent_linked",status:"live",active:true,variant_count:1,price_gross_min:"19.90",price_gross_max:"19.90",variants:[]};
  const partial={...linked,id:"57121d51-a145-4539-83f4-6b9f7922270a",display_sku:"XW-002",name:"Historische Ausgabe",catalog_membership:"variant_linked",review_required:true};
  const internal={...linked,id:"075367b9-2c5f-4106-bc88-90c4705efabc",display_sku:"LOCAL",name:"Interner Entwurf",catalog_membership:"unlinked",status:"draft"};
  const queries:string[]=[];
  await page.route("**/api/**",async route=>{
    const url=new URL(route.request().url());
    if(url.pathname.endsWith("/products")) {
      const scope=url.searchParams.get("catalog_scope")??"";queries.push(scope);
      const items=scope==="wix_linked"?[linked,partial]:scope==="unlinked"?[internal]:[linked,partial,internal];
      await route.fulfill({json:{items,total:items.length,limit:2000,offset:0}});
    } else if(url.pathname.endsWith("/catalog-export/options")) await route.fulfill({json:{fields:{sku:"SKU",title:"Titel"},price_lists:[]}});
    else if(url.pathname.endsWith("/catalog-export/profiles")) await route.fulfill({json:[]});
    else if(url.pathname.endsWith("/catalog-export/preview")) {
      expect(route.request().postDataJSON()).toMatchObject({scope:"unlinked",selected_ids:[internal.id]});
      await route.fulfill({json:{headers:["SKU"],rows:[["LOCAL"]],row_count:1,warnings:{},token:"a".repeat(64)}});
    } else await route.abort();
  });
  await page.goto("./products");
  const physicalDuplicateLink=page.getByRole("link",{name:"Produkt physisch duplizieren"});
  await expect(physicalDuplicateLink).toHaveAttribute("href","https://www.xeisworks.at/duplicateproductasphysical");
  await expect(physicalDuplicateLink).toHaveAttribute("target","_blank");
  await expect(physicalDuplicateLink).toHaveAttribute("rel","noopener noreferrer");
  await expect(page.getByLabel("Datenbasis",{exact:true})).toHaveValue("wix_linked");
  await expect(page.getByText("Wix-Produkt verknüpft",{exact:true})).toBeVisible();
  await expect(page.getByText("Nur Varianten verknüpft · prüfen",{exact:true})).toBeVisible();
  await expect(page.getByText("Interner Entwurf",{exact:true})).toHaveCount(0);
  await page.getByLabel("XW-001 auswählen").check();
  await expect(page.getByRole("button",{name:"Exportieren (1)"})).toBeEnabled();
  await page.screenshot({path:info.outputPath("catalog-scope.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await page.getByLabel("Datenbasis",{exact:true}).selectOption("unlinked");
  await expect(page.getByText("Interner Entwurf",{exact:true})).toBeVisible();
  await expect(page.getByRole("button",{name:"Exportieren",exact:true})).toBeEnabled();
  await expect(page.getByText("Cabernet",{exact:true})).toHaveCount(0);
  await page.getByLabel("LOCAL auswählen").check();
  await page.getByRole("button",{name:"Exportieren (1)"}).click();
  await expect(page.getByLabel("Datenbasis",{exact:true})).toHaveValue("unlinked");
  await expect(page.getByLabel("Exportprofil")).toHaveValue("Datenprüfung");
  await expect(page.getByLabel("Auswahl")).toHaveValue("selected");
  await page.getByRole("button",{name:"Vorschau erstellen"}).click();
  await expect(page.getByText("LOCAL",{exact:true})).toBeVisible();
  expect(queries).toEqual(["wix_linked","unlinked"]);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});


test("historical Wix scope is separate and export stays internal", async ({page},info)=>{
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  const historical={id:"5ed5e026-046b-4d80-b954-567a693d0a6f",display_sku:"XW-ALT",name:"Historische Ausgabe",catalog_membership:"historical",catalog_mapping_review:true,status:"live",active:true,variant_count:1,historical_variant_count:1,price_gross_min:"19.90",price_gross_max:"19.90",variants:[]};
  await page.route("**/api/**",async route=>{
    const url=new URL(route.request().url());
    if(url.pathname.endsWith("/products")) {
      const items=url.searchParams.get("catalog_scope")==="historical"?[historical]:[];
      await route.fulfill({json:{items,total:items.length,limit:2000,offset:0}});
    } else if(url.pathname.endsWith("/catalog-export/options")) await route.fulfill({json:{fields:{sku:"SKU",title:"Titel"},price_lists:[]}});
    else if(url.pathname.endsWith("/catalog-export/profiles")) await route.fulfill({json:[]});
    else if(url.pathname.endsWith("/catalog-export/preview")) {
      expect(route.request().postDataJSON()).toMatchObject({scope:"historical",selected_ids:[historical.id]});
      await route.fulfill({json:{headers:["SKU"],rows:[["XW-ALT"]],row_count:1,warnings:{},token:"a".repeat(64)}});
    } else await route.abort();
  });
  await page.goto("./products");
  await expect(page.getByText("Historische Ausgabe",{exact:true})).toHaveCount(0);
  await page.getByLabel("Datenbasis",{exact:true}).selectOption("historical");
  await expect(page.getByText("Wix-Entfall bestätigt",{exact:true})).toBeVisible();
  await expect(page.getByText(/Lager- und Belegreferenzen bleiben erhalten/)).toBeVisible();
  await page.getByLabel("XW-ALT auswählen").check();
  await page.screenshot({path:info.outputPath("historical-scope.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await page.getByRole("button",{name:"Exportieren (1)"}).click();
  await expect(page.getByLabel("Datenbasis",{exact:true})).toHaveValue("historical");
  await expect(page.getByLabel("Dateiformat").locator('option[value="zip"]')).toHaveAttribute("disabled", "");
  await page.getByRole("button",{name:"Vorschau erstellen"}).click();
  await expect(page.getByText("XW-ALT",{exact:true})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
