import { expect, test } from "./fixture";
import type { WixEditOperation } from "../src/api/types";

test("category membership protects primary and system, reviews exact change and confirms readback", async ({page}, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  const categories = [{id:"primary",name:"Blasorchester",visible:true},{id:"old",name:"Neuheiten",visible:true},
    {id:"new",name:"Konzertmusik",visible:false,path:["Noten","Konzertmusik"]}];
  let members = ["system","primary","old"];
  let token = "1".repeat(64);
  let operation: WixEditOperation | null = null;
  let writes = 0;
  const product = {id:"test-product",name:"Cabernet",sku:"XW-TEST",product_type:"physical",row_version:4,attributes:{}};
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/wix-edit/recheck")) {
      members = [...members,"new"];
      operation = {...operation!,state:"confirmed"};
      await route.fulfill({json:operation});
    } else if (path.endsWith("/wix-categories")) {
      if (route.request().method() === "GET") await route.fulfill({json:{external_id:"parent",system_category_id:"system",
        direct_category_ids:members,main_category_id:"primary",categories,base_token:token,row_version:4,can_write:true,pending:operation}});
      else {
        writes++;
        expect(route.request().postDataJSON()).toEqual({expected_row_version:4,base_token:token,category_id:"new",add:true});
        if (writes === 1) {
          token = "2".repeat(64);
          await route.fulfill({status:409,json:{detail:"Wix category membership changed"}});
        } else {
          operation = {event_id:"job",category_edit:true,category_id:"new",add:true,state:"queued"};
          await route.fulfill({status:202,json:operation});
        }
      }
    } else if (path.endsWith("/wix-edit")) await route.fulfill({json:{external_id:"parent",row_version:4,base_token:token,
      revision:"1",catalog_version:"v3",values:{name:product.name,description:"Text",visible:false},can_write:true,pending:operation}});
    else if (path.endsWith("/test-product")) await route.fulfill({json:product});
    else if (path.endsWith("/channels")) await route.fulfill({json:[{channel:"wix",entity_type:"product",external_id:"parent"}]});
    else if (path.endsWith("/conflicts")) await route.fulfill({json:{total:0,items:[]}});
    else if (path.endsWith("/readiness")) await route.fulfill({json:{wix_ready:true}});
    else await route.fulfill({json:[]});
  });
  await page.goto("./products/test-product");
  await page.getByRole("button",{name:"Wix-Shop bearbeiten"}).click();
  await page.getByRole("button",{name:"Kategorien",exact:true}).click();
  const editor = page.getByRole("region",{name:"Wix Kategorieverwaltung"});
  await expect(editor.getByText("Systemkategorie · geschützt")).toBeVisible();
  await expect(editor.getByText("Hauptkategorie · geschützt")).toBeVisible();
  await expect(editor.getByRole("button",{name:"Entfernen: Blasorchester"})).toHaveCount(0);
  await editor.getByLabel("Kategorien suchen").fill("Konzert");
  await editor.getByRole("button",{name:"Hinzufügen: Konzertmusik"}).click();
  await page.getByRole("button",{name:"Shoptext & Sichtbarkeit"}).click();
  await expect(page.getByText("Nicht gespeicherte Änderungen verwerfen?")).toBeVisible();
  await page.getByRole("button",{name:"Im Editor bleiben"}).click();
  const submit = editor.getByRole("button",{name:"Geprüften Wix-Auftrag erstellen"});
  const review = editor.getByLabel("Ich bestätige die genaue Änderung.");
  await expect(submit).toBeDisabled();
  await review.check();
  await submit.click();
  await expect(editor.getByRole("alert")).toContainText("Wix category membership changed");
  await editor.getByRole("button",{name:"Wix-Stand neu laden"}).click();
  await expect(review).not.toBeChecked();
  await review.check();
  await submit.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("category-review.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await submit.click();
  await expect(editor.getByRole("status")).toContainText("Kategorieauftrag · Auftrag gespeichert");
  expect(writes).toBe(2);
  await page.reload();
  await page.getByRole("button",{name:"Wix-Shop bearbeiten"}).click();
  await page.getByRole("button",{name:"Kategorien",exact:true}).click();
  await expect(editor.getByRole("button",{name:"Entfernen: Neuheiten"})).toBeDisabled();
  await editor.getByRole("button",{name:"Status prüfen"}).click();
  await expect(editor.getByRole("status")).toContainText("Wix bestätigt");
  await expect(editor.getByRole("button",{name:"Entfernen: Konzertmusik"})).toBeEnabled();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});
