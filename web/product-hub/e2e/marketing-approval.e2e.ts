import { expect, selectProductTab, test } from "./fixture";

test("marketing approval requires reviewed image and exports only approved media", async ({ page }, info) => {
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token", "synthetic"));
  const image = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aD30AAAAASUVORK5CYII=", "base64");
  let approved = false;
  let version = 1;
  const product = {id:"product",name:"Cabernet",sku:"XW-TEST",product_type:"physical",attributes:{},row_version:1};
  const sample = {id:"sample",product_id:product.id,role:"SAMPLE_SCORE",storage_kind:"OBJECT_STORAGE",source_channel:"sample-page-render",mime_type:"image/jpeg",health_status:"ok",uri:"r2://private/sample",size_bytes:512,sort_order:1};
  await page.route("**/api/**", async route=>{
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/preview") && path.includes("/assets/sample")) await route.fulfill({body:image,contentType:"image/png"});
    else if (path.endsWith("/approval")) {
      const body = route.request().postDataJSON();
      expect(body.expected_row_version).toBe(version);
      approved = body.approved; version++;
      await route.fulfill({json:{asset_id:"sample",approved,row_version:version}});
    } else if(path.endsWith("/assets")) await route.fulfill({json:[{...sample,public_share_allowed:approved,row_version:version},{...sample,id:"source",role:"PRINT_PDF",storage_kind:"ONEDRIVE",public_share_allowed:false,row_version:1}]});
    else if(path.endsWith("/product")) await route.fulfill({json:product});
    else if(path.endsWith("/channels")) await route.fulfill({json:[{id:"wix",channel:"wix",entity_type:"product",external_id:"wix-product"}]});
    else if(path.endsWith("/conflicts")) await route.fulfill({json:{items:[],total:0}});
    else if(path.endsWith("/readiness")) await route.fulfill({json:{}});
    else await route.fulfill({json:[]});
  });
  await page.goto("./products/product");
  await selectProductTab(page,"assets","Assets / Print");
  const panel = page.getByRole("region",{name:"Marketingfreigabe"});
  await expect(panel.getByRole("button",{name:"Für Marketing freigeben"})).toBeDisabled();
  await panel.getByRole("button",{name:"Vorschau anzeigen"}).click();
  await expect(panel.getByRole("img")).toBeVisible();
  await panel.getByLabel("Vorschau geprüft").check();
  await panel.screenshot({path:info.outputPath("marketing-approval.png")});
  await panel.getByRole("button",{name:"Für Marketing freigeben"}).click();
  await expect(panel.getByText("Freigegeben",{exact:true})).toBeVisible();
  await panel.getByRole("button",{name:"Freigabe widerrufen"}).click();
  await expect(panel.getByText("Noch nicht freigegeben")).toBeVisible();
  expect(approved).toBe(false);
  await expect(panel.getByText("PRINT_PDF",{exact:true})).toHaveCount(0);
});
