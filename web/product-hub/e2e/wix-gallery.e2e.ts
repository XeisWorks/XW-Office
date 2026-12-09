import { expect, test } from "./fixture";
import type { WixEditOperation, WixGalleryPreview } from "../src/api/types";

test("Wix gallery reviews ordering and option media together", async ({page},info)=>{
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  const cover={id:"cover",altText:"Cover.jpg"},back={id:"back",altText:"Rückseite.jpg"};
  let items=[cover,back];
  let choices: WixGalleryPreview["choices"]=[{option_id:"o",option_name:"Besetzung",choice_id:"a",choice_name:"Quartett",media_ids:["cover"]},
    {option_id:"o",option_name:"Besetzung",choice_id:"b",choice_name:"Quintett",media_ids:["back"]}];
  let operation: WixEditOperation|null=null;
  let writes=0;
  const product={id:"test-product",name:"Cabernet",sku:"XW-TEST",product_type:"physical",row_version:4,attributes:{}};
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith("/wix-gallery")){
      if(route.request().method()==="GET") await route.fulfill({json:{external_id:"parent",revision:"1",items,choices,display:[],row_version:4,base_token:"a".repeat(64),can_write:true,pending:operation}});
      else {
        writes++;
        expect(route.request().postDataJSON()).toEqual({expected_row_version:4,base_token:"a".repeat(64),media_ids:["back","cover"],
          choice_media:[{option_id:"o",choice_id:"a",media_ids:["back"]}]});
        operation={event_id:"job",gallery_edit:true,state:"queued"};
        await route.fulfill({status:202,json:operation});
      }
    } else if(path.endsWith("/wix-edit/recheck")){
      items=[back,cover]; choices=[{...choices[0],media_ids:["back"]},choices[1]];
      operation={...operation!,state:"confirmed"};
      await route.fulfill({json:operation});
    } else if(path.endsWith("/wix-edit")) await route.fulfill({json:{external_id:"parent",row_version:4,base_token:"a".repeat(64),
      revision:"1",catalog_version:"v3",values:{name:product.name,description:"Text",visible:false},can_write:true,pending:operation}});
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
  await expect(editor.getByRole("button",{name:"Cover.jpg entfernen"})).toBeDisabled();
  await editor.getByRole("button",{name:"Cover.jpg nach unten"}).click();
  const choice=editor.getByRole("group",{name:"Besetzung · Quartett"});
  await choice.getByLabel("Cover.jpg").uncheck();
  await choice.getByLabel("Rückseite.jpg").check();
  const submit=editor.getByRole("button",{name:"Geprüften Medienauftrag erstellen"});
  await expect(submit).toBeDisabled();
  await editor.getByLabel("Ich bestätige die Galerie und Optionszuordnungen.").check();
  await submit.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("gallery-review.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await submit.click();
  await expect(editor.getByRole("status")).toContainText("Medienauftrag · Auftrag gespeichert");
  expect(writes).toBe(1);
  await page.reload();
  await page.getByRole("button",{name:"Wix-Shop bearbeiten"}).click();
  await page.getByRole("button",{name:"Medien",exact:true}).click();
  await expect(editor.getByRole("button",{name:"Cover.jpg nach unten"})).toBeDisabled();
  await editor.getByRole("button",{name:"Status prüfen"}).click();
  await expect(editor.getByRole("status")).toContainText("Wix bestätigt");
  await expect(editor.getByText("1 · Rückseite.jpg")).toBeVisible();
  await expect(choice.getByLabel("Rückseite.jpg")).toBeChecked();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
