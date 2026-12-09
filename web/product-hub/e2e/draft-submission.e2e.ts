import { expect, test } from "./fixture";

test("saved music draft resumes, records two sale variants and commits one reviewed handoff", async ({page},info) => {
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  let draft={id:"draft-1",source_product_id:null,template_code:"",current_step:1,schema_version:1,completed_steps:[1],
    data:{title_full:"Cabernet",product_type:"physical"},row_version:1, options:[],variants:[],submission:{} } as Record<string, unknown>;
  let submits=0;
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/product-drafts/templates")) await route.fulfill({json:[]});
    else if(path.endsWith("/product-drafts")) await route.fulfill({json:[draft]});
    else if(path.endsWith("/product-drafts/draft-1/sales")){
      const body=route.request().postDataJSON();
      expect(body).toMatchObject({expected_row_version:1,option_name:"Besetzung",sevdesk_category_id:"7",
        variants:[{sku:"XW-123",choice:"Gross",price_gross:"19.90",tax_rate:"10"},{sku:"XW-124",choice:"Klein",price_gross:"12.90",tax_rate:"10"}]});
      draft={...draft,row_version:2,data:{...draft.data as object,sevdesk_category_id:"7",sevdesk_category_name:"Noten"},
        options:[{id:"option-1",name:"Besetzung",values:["Gross","Klein"]}],
        variants:body.variants.map((v: {sku:string;choice:string;price_gross:string;tax_rate:string},i:number)=>({...v,id:`v${i+1}`,selected:true,option_values:{Besetzung:v.choice},currency:"EUR"}))};
      await route.fulfill({json:draft});
    } else if(path.endsWith("/product-drafts/draft-1/submit")){
      submits++;
      expect(route.request().postDataJSON()).toEqual({expected_row_version:2,default_variant_id:"v1",reviewed:true});
      const submission={draft_id:"draft-1",product_id:"product-1",event_ids:["job-1","job-2"],reviewed_row_version:2,default_variant_id:"v1"};
      draft={...draft,submission,row_version:3};
      await route.fulfill({status:202,json:submission});
    } else if(path.endsWith("/product-drafts/draft-1")) await route.fulfill({json:draft});
    else if(path.endsWith("/product-onboarding/options")) await route.fulfill({json:{sevdesk_categories:[{id:"7",name:"Noten"}]}});
    else if(path.endsWith("/onedrive/children")||path.endsWith("/covers/templates"))await route.fulfill({json:[]});
    else if(path.endsWith("/covers/configuration"))await route.fulfill({json:{output_width_px:100,output_height_px:100}});
    else if(path.endsWith("/covers/font-readiness"))await route.fulfill({json:{export_ready:true,missing_families:[]}});
    else await route.abort();
  });
  await page.goto("./products/wizard");
  await page.getByRole("button",{name:"Cabernet · Version 1"}).click();
  await expect(page).toHaveURL(/draft=draft-1/);
  await page.getByLabel("SKU 1",{exact:true}).fill("XW-123");
  await page.getByLabel("Bruttopreis EUR 1").fill("19.90");
  await page.getByRole("button",{name:"Weitere Variante"}).click();
  await page.getByLabel("Auswahl 1").fill("Gross");
  await page.getByLabel("SKU 2",{exact:true}).fill("XW-124");
  await page.getByLabel("Auswahl 2").fill("Klein");
  await page.getByLabel("Bruttopreis EUR 2").fill("12.90");
  await page.getByRole("combobox",{name:"sevDesk-Kategorie",exact:true}).selectOption("7");
  await page.getByRole("button",{name:"Verkauf speichern"}).click();
  await expect(page.getByText("Verkaufsdaten gespeichert.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("SKU 2",{exact:true})).toHaveValue("XW-124");
  await expect(page.getByRole("button",{name:"Anlageaufträge speichern"})).toBeDisabled();
  await page.getByRole("combobox",{name:"Standardvariante"}).selectOption("v1");
  await page.getByLabel("Ich habe die gespeicherten Angaben geprüft.").check();
  await page.screenshot({path:info.outputPath("draft-sales.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await page.getByRole("button",{name:"Anlageaufträge speichern"}).click();
  await expect(page.getByText("Entwurf übergeben")).toBeVisible();
  await expect(page.getByRole("link",{name:"Auftrag 2 öffnen"})).toHaveAttribute("href",/onboarding-jobs\/job-2/);
  await page.reload();
  await expect(page.getByText("Entwurf übergeben")).toBeVisible();
  expect(submits).toBe(1);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
