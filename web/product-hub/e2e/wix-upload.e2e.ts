import { expect, test } from "./fixture";
import type { WixEditOperation } from "../src/api/types";

test("approved upload and gallery assignment are independently reviewed", async ({page},info)=>{
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  const product={id:"test-product",name:"Cabernet",sku:"XW-TEST",product_type:"physical",row_version:4,attributes:{}};
  let operation: WixEditOperation|null=null, uploaded=false, assigned=false, writes=0, galleryWrites=0;
  const candidate={asset_id:"asset-1",row_version:1,sha256:"a".repeat(64),size:839680,mime_type:"image/jpeg",name:"Cover.jpg"};
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/wix-upload")){
      if(route.request().method()==="GET") await route.fulfill({json:{candidates:uploaded?[]:[candidate],row_version:4,base_token:"u",can_write:true,pending:operation}});
      else {
        writes++;
        expect(route.request().postDataJSON()).toEqual({expected_row_version:4,base_token:"u",asset_id:"asset-1"});
        operation={event_id:"upload",media_upload:true,state:"queued"};
        await route.fulfill({status:202,json:operation});
      }
    } else if(path.endsWith("/wix-gallery")){
      if(route.request().method()==="GET") await route.fulfill({json:{external_id:"parent",revision:"1",items:assigned?[{id:"new.jpg"}]:[],choices:[{option_id:"o",option_name:"Besetzung",choice_id:"a",choice_name:"Quartett",media_ids:[]}],display:[],uploaded:uploaded?[{id:"new.jpg",name:"Cover.jpg"}]:[],row_version:5,base_token:"g",can_write:true,pending:operation}});
      else {
        galleryWrites++;
        expect(route.request().postDataJSON()).toEqual({expected_row_version:5,base_token:"g",media_ids:["new.jpg"],choice_media:[]});
        operation={event_id:"gallery",gallery_edit:true,state:"queued"};
        await route.fulfill({status:202,json:operation});
      }
    } else if(path.endsWith("/wix-edit/recheck")){
      if(operation?.media_upload) uploaded=true; else assigned=true;
      operation={...operation!,state:"confirmed"};
      await route.fulfill({json:operation});
    } else if(path.endsWith("/wix-edit")) await route.fulfill({json:{external_id:"parent",row_version:4,base_token:"a",revision:"1",catalog_version:"v3",values:{name:product.name,description:"Text",visible:false},can_write:true,pending:operation}});
    else if(path.endsWith("/test-product")) await route.fulfill({json:product});
    else if(path.endsWith("/channels")) await route.fulfill({json:[{channel:"wix",entity_type:"product",external_id:"parent"}]});
    else if(path.endsWith("/conflicts")) await route.fulfill({json:{total:0,items:[]}});
    else if(path.endsWith("/readiness")) await route.fulfill({json:{wix_ready:true}});
    else await route.fulfill({json:[]});
  });
  await page.goto("./products/test-product");
  await page.getByRole("button",{name:"Wix-Shop bearbeiten"}).click();
  await page.getByRole("button",{name:"Medien",exact:true}).click();
  const editor=page.getByRole("region",{name:"Wix Medienverwaltung"});
  await editor.getByRole("button",{name:"Freigegebene Bilder laden"}).click();
  await editor.getByLabel("Bild auswählen").selectOption("asset-1");
  const upload=editor.getByRole("button",{name:"Geprüften Upload-Auftrag erstellen"});
  await expect(upload).toBeDisabled();
  await editor.getByLabel("Bild wird als öffentliches Wix-Medium hochgeladen. Noch nicht im Shop zugeordnet.").check();
  await upload.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("upload-review.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await upload.click();
  await expect(editor.getByRole("status")).toContainText("Upload-Auftrag · Auftrag gespeichert");
  expect(writes).toBe(1);
  await editor.getByRole("button",{name:"Status prüfen"}).click();
  await editor.getByRole("button",{name:"Zur Galerie hinzufügen"}).click();
  await expect(editor.getByRole("group",{name:"Besetzung · Quartett"}).getByLabel("Cover.jpg")).toBeDisabled();
  const save=editor.getByRole("button",{name:"Geprüften Medienauftrag erstellen"});
  await expect(save).toBeDisabled();
  await editor.getByLabel("Ich bestätige die Galerie und Optionszuordnungen.").check();
  await save.click();
  await editor.getByRole("button",{name:"Status prüfen"}).click();
  await expect(editor.getByRole("group",{name:"Besetzung · Quartett"}).getByLabel("Cover.jpg")).toBeEnabled();
  await editor.getByRole("button",{name:"Freigegebene Bilder laden"}).click();
  await expect(editor.getByText("Keine weiteren freigegebenen Bilder verfügbar.")).toBeVisible();
  expect(writes).toBe(1); expect(galleryWrites).toBe(1);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
