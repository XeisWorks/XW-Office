import { expect,test } from "./fixture";
import type { WixEditOperation } from "../src/api/types";
test("digital sales PDF is pinned, privately uploaded and separately assigned",async({page},info)=>{
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  const product={id:"test-product",name:"Cabernet",sku:"XW-TEST",product_type:"digital",row_version:4,attributes:{}};
  const variant={id:"v1",sku:"XW-TEST-PDF",name:"PDF",active:false,is_default:true,stock_enabled:false,row_version:1};
  let operation:WixEditOperation|null=null,attached=false,uploaded=false,assigned=false,uploads=0,assignments=0;
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/onedrive/children")) await route.fulfill({json:[{drive_id:"drive",item_id:"item",name:"Partitur.pdf",etag:"etag-1",size:12582912,is_folder:false},{drive_id:"drive",item_id:"oversize",name:"Zu gross.pdf",etag:"etag-2",size:84934656,is_folder:false}]});
    else if(path.endsWith("/assets/onedrive")){
      expect(route.request().postDataJSON()).toEqual({role:"SALES_PDF",drive_id:"drive",item_id:"item",variant_id:"v1",expected_etag:"etag-1"});
      attached=true;await route.fulfill({status:201,json:{id:"asset-1"}});
    } else if(path.endsWith("/wix-digital")) await route.fulfill({json:{candidates:attached&&!uploaded?[{asset_id:"asset-1",name:"Partitur.pdf",size:12582912}]:[],uploaded:uploaded&&!assigned?[{id:"private-file",name:"Partitur.pdf"}]:[],has_file:assigned,row_version:uploaded?5:4,base_token:uploaded?"assign":"upload",can_write:true,pending:operation}});
    else if(path.endsWith("/wix-digital/upload")){
      uploads++;expect(route.request().postDataJSON()).toEqual({expected_row_version:4,base_token:"upload",asset_id:"asset-1"});
      operation={event_id:"upload",variant_id:"v1",digital_upload:true,media_upload:true,state:"queued"};await route.fulfill({status:202,json:operation});
    }else if(path.endsWith("/wix-digital/assign")){
      assignments++;expect(route.request().postDataJSON()).toEqual({expected_row_version:5,base_token:"assign",file_id:"private-file"});
      operation={event_id:"assign",variant_id:"v1",digital_assign:true,state:"queued"};await route.fulfill({status:202,json:operation});
    }else if(path.endsWith("/wix-edit/recheck")){
      if(operation?.digital_upload)uploaded=true;else assigned=true;
      operation={...operation!,state:"confirmed"};await route.fulfill({json:operation});
    }else if(path.includes("/variants/")&&path.endsWith("/wix-edit"))await route.fulfill({json:{external_id:"parent",external_variant_id:"v1",sku:variant.sku,row_version:4,variant_row_version:1,base_token:"v",revision:"1",catalog_version:"v3",values:{price_gross:"10",variant_visible:false},can_write:true,can_edit_weight:false,can_edit_visibility:false,pending:operation}});
    else if(path.endsWith("/test-product"))await route.fulfill({json:product});
    else if(path.endsWith("/variants"))await route.fulfill({json:[variant]});
    else if(path.endsWith("/channels"))await route.fulfill({json:[{channel:"wix",entity_type:"product",external_id:"parent"},{channel:"wix",entity_type:"variant",internal_entity_id:"v1",external_id:"v1",external_parent_id:"parent"}]});
    else if(path.endsWith("/conflicts"))await route.fulfill({json:{total:0,items:[]}});
    else if(path.endsWith("/readiness"))await route.fulfill({json:{wix_ready:true}});
    else await route.fulfill({json:[]});
  });
  await page.goto("./products/test-product?tab=variants");
  const variantEditor=page.getByRole("region",{name:"Wix Variantenbearbeitung"});
  await variantEditor.getByLabel("Variante",{exact:true}).selectOption("v1");
  await variantEditor.getByRole("button",{name:"Digitale Verkaufsdatei verwalten"}).click();
  const editor=page.getByRole("region",{name:"Digitale Verkaufsdatei"});
  await editor.getByRole("button",{name:"OneDrive öffnen"}).click();
  await expect(editor.getByRole("button",{name:"Auswählen: Zu gross.pdf"})).toBeDisabled();
  await editor.getByRole("button",{name:"Auswählen: Partitur.pdf"}).click();
  const upload=editor.getByRole("button",{name:"Private PDF hochladen"});
  await expect(upload).toBeDisabled();
  expect(attached).toBe(false);
  await editor.getByLabel("Diese Datei ist die freigegebene Verkaufs-PDF dieser Variante.").check();
  await upload.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("digital-upload.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await upload.click();
  await expect(editor.getByRole("status")).toContainText("Auftrag gespeichert");
  await editor.getByRole("button",{name:"Status prüfen"}).click();
  await editor.getByLabel("Privat bestätigt").selectOption("private-file");
  const assign=editor.getByRole("button",{name:"Datei der Variante zuordnen"});
  await expect(assign).toBeDisabled();
  await editor.getByLabel("Ich bestätige die Zuordnung dieser Verkaufsdatei.").check();
  await assign.click();
  await editor.getByRole("button",{name:"Status prüfen"}).click();
  await expect(editor.getByText("Variante XW-TEST-PDF · Wix-Datei vorhanden")).toBeVisible();
  expect(uploads).toBe(1);expect(assignments).toBe(1);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
