import { expect, expectDownload, test } from "./fixture";
import { createHash } from "node:crypto";

test("product LAYOUT creates deck sheet, reviewed cover and durable sample job", async ({page},info)=>{
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  const image=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aD30AAAAASUVORK5CYII=","base64");
  const digest=createHash("sha256").update(image).digest("hex");
  const product={id:"product",name:"Cabernet",sku:"XW-TEST",product_type:"physical",attributes:{music_attributes:{composer:"Verified composer"}},row_version:1};
  const source={id:"source",product_id:product.id,role:"PRINT_PDF",storage_kind:"ONEDRIVE",source_version:"v1",original_filename:"Cabernet Gesamt.pdf",health_status:"ok",uri:"onedrive://private/source",public_share_allowed:false,row_version:1};
  let saved=false;let queued=false;let completed=false;
  const job=()=>({id:"job1",product_id:product.id,source_asset_id:source.id,status:completed?"succeeded":"queued",recipe:{pages:[1,3,4]},output_manifest:completed?[{asset_id:"sample",page_number:1}]:[],created_at:"2026-12-09T10:00:00Z"});
  await page.route("**/api/**",async route=>{
    const url=new URL(route.request().url()); const path=url.pathname;
    if(path.endsWith("/deck-sheet")){expect(route.request().postDataJSON().title).toBe("Cabernet");await route.fulfill({body:url.searchParams.get("preview")==="true"?image:Buffer.from("%PDF-synthetic"),contentType:url.searchParams.get("preview")==="true"?"image/png":"application/pdf"});}
    else if(path.endsWith("/covers/templates"))await route.fulfill({json:[{item_id:"template",name:"Blasmusik",etag:"v1",size:100}]});
    else if(path.endsWith("/font-readiness"))await route.fulfill({json:{available_families:["Verified"],missing_families:[],export_ready:true}});
    else if(path.endsWith("/thumbnail")||path.endsWith("/covers/preview"))await route.fulfill({body:image,contentType:"image/png"});
    else if(path.endsWith("/product-layout/product/cover")){expect(route.request().postDataJSON().expected_digest).toBe(digest);saved=true;await route.fulfill({json:{id:"cover"}});}
    else if(path.endsWith("/source/source"))await route.fulfill({json:{page_count:6}});
    else if(path.endsWith("/source/source/page/3"))await route.fulfill({body:image,contentType:"image/png"});
    else if(path.endsWith("/asset-jobs/sample-pages")){expect(route.request().postDataJSON()).toEqual({source_asset_id:"source",pages:[1,3,4],watermarked_pages:[]});queued=true;await route.fulfill({json:job()});}
    else if(path.endsWith("/sample-jobs"))await route.fulfill({json:queued?[job()]:[]});
    else if(path.endsWith("/assets"))await route.fulfill({json:[source]});
    else if(path.endsWith("/product"))await route.fulfill({json:product});
    else if(path.endsWith("/channels"))await route.fulfill({json:[{id:"wix",channel:"wix",entity_type:"product",external_id:"wix-product"}]});
    else if(path.endsWith("/conflicts"))await route.fulfill({json:{items:[],total:0}});
    else if(path.endsWith("/readiness"))await route.fulfill({json:{}});
    else await route.fulfill({json:[]});
  });
  await page.goto("./products/product?tab=layout");
  const deck=page.getByRole("region",{name:"Deckblatt erstellen"});await expect(deck.getByLabel("Titel",{exact:true})).toHaveValue("Cabernet");
  await deck.getByRole("button",{name:"Deckblatt-Vorschau"}).click();await expect(deck.getByRole("img",{name:"Deckblatt Vorschau"})).toBeVisible();
  await expectDownload(page,info,()=>deck.getByRole("button",{name:"PDF herunterladen"}).click(),"deckblatt.pdf");
  const cover=page.getByRole("region",{name:"Cover gestalten"});await cover.getByRole("button",{name:"Vorlagen laden"}).click();await cover.getByRole("combobox",{name:"Vorlage",exact:true}).selectOption("template");
  await cover.getByRole("button",{name:"Cover-Vorschau"}).click();await expect(cover.getByRole("img",{name:"Cover Vorschau"})).toBeVisible();await cover.getByRole("button",{name:"Privates Cover speichern"}).click();await expect(cover.getByText(/Cover privat gespeichert/)).toBeVisible();expect(saved).toBe(true);
  const sample=page.getByRole("region",{name:"Beispielseiten erstellen"});await sample.getByRole("combobox",{name:"Versionierte Quelle"}).selectOption("source");await sample.getByRole("button",{name:"PDF prüfen"}).click();await expect(sample.getByText(/6 Seiten/)).toBeVisible();
  await sample.getByLabel("Seite zur Vorschau").fill("3");await sample.getByRole("button",{name:"Seitenvorschau öffnen"}).click();await expect(sample.getByRole("img",{name:"Notenseite 3 Vorschau"})).toBeVisible();await sample.getByRole("button",{name:"Seitenvorschau schließen"}).click();await expect(sample.getByRole("img",{name:"Notenseite 3 Vorschau"})).toHaveCount(0);
  await sample.getByLabel("Reguläre Seiten").fill("1,3-4");await sample.getByLabel("Reguläre Seiten").press("Enter");await expect(sample.getByText("Wartet auf Worker")).toBeVisible();
  completed=true;await sample.getByRole("button",{name:"Aufträge aktualisieren"}).click();await expect(sample.getByText("Erzeugt · privat")).toBeVisible();
  await page.getByRole("region",{name:"LAYOUT am Produkt"}).screenshot({path:info.outputPath("product-layout.png")});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
