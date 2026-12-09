import { expect, test } from "./fixture";
import type { WixEditOperation, WixMetadataChanges, WixMetadataPreview } from "../src/api/types";

test("reviewed metadata keeps shared sections and reconciles external additions before durable save", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("xw_product_hub_token", "synthetic"));
  let source: WixMetadataPreview["values"] = {
    brand: {id: "brand-a", name: "XeisWorks"}, main_category_id: "cat-a", direct_category_ids: ["cat-a", "cat-b"],
    info_sections: [
      {id: "shared-1", title: "Lieferumfang", text: "Partitur und Einzelstimmen.", fingerprint: "s1"},
      {id: "shared-2", title: "Besetzung", text: "7-stimmig.", fingerprint: "s2"},
    ],
  };
  const brands = [{id: "brand-a", name: "XeisWorks"}, {id: "brand-b", name: "XeisWorks Verlag"}];
  const categories = [{id: "cat-a", name: "Noten", visible: true, path: ["Noten"]},
    {id: "cat-b", name: "Blasorchester", visible: true, path: ["Noten", "Blasorchester"]}];
  let revision = "1";
  let operation: WixEditOperation | null = null;
  let writes = 0;
  let accepted: WixMetadataChanges | undefined;
  const product = {id: "test-product", name: "Cabernet", sku: "XW-TEST", product_type: "physical", row_version: 4, attributes: {}};
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/wix-edit/recheck")) {
      source = {...source, brand: brands[1], main_category_id: "cat-b", info_sections: [
        source.info_sections![0], {id: "new-copy", title: "Besetzung", text: "7-stimmig, flexibel besetzbar.", fingerprint: "new"},
        source.info_sections![2],
      ]};
      operation = {...operation!, state: "confirmed"};
      revision = "3";
      await route.fulfill({json: operation});
    } else if (path.endsWith("/wix-metadata")) {
      if (route.request().method() === "GET") {
        await route.fulfill({json: {external_id: "parent", row_version: operation ? 5 : 4, base_token: revision.repeat(64),
          revision, catalog_version: "v3", values: source, brands, categories, can_write: true, pending: operation}});
      } else {
        writes++;
        const body = route.request().postDataJSON();
        if (writes === 1) {
          expect(body.changes).toEqual({brand_id: "brand-b", main_category_id: "cat-b", info_sections: [
            {id: "shared-1"}, {title: "Besetzung", text: "7-stimmig, flexibel besetzbar."},
          ]});
          source.info_sections!.push({id: "external", title: "Neu in Wix", text: "Nicht löschen.", fingerprint: "s3"});
          revision = "2";
          await route.fulfill({status: 409, json: {detail: "Wix metadata changed"}});
        } else {
          expect(body.base_token).toBe("2".repeat(64));
          accepted = body.changes;
          expect(accepted).toEqual({brand_id: "brand-b", main_category_id: "cat-b", info_sections: [
            {id: "shared-1"}, {title: "Besetzung", text: "7-stimmig, flexibel besetzbar."}, {id: "external"},
          ]});
          operation = {event_id: "job", metadata_edit: true, state: "queued", changes: accepted};
          await route.fulfill({status: 202, json: operation});
        }
      }
    } else if (path.endsWith("/wix-edit")) await route.fulfill({json: {external_id: "parent", row_version: 4, base_token: revision.repeat(64),
      revision, catalog_version: "v3", values: {name: product.name, description: "Text", visible: false}, can_write: true, pending: operation}});
    else if (path.endsWith("/test-product")) await route.fulfill({json: {...product, brand_name: source.brand?.name}});
    else if (path.endsWith("/channels")) await route.fulfill({json: [{channel: "wix", entity_type: "product", external_id: "parent"}]});
    else if (path.endsWith("/conflicts")) await route.fulfill({json: {total: 0, items: []}});
    else if (path.endsWith("/readiness")) await route.fulfill({json: {wix_ready: true}});
    else await route.fulfill({json: []});
  });
  await page.goto("./products/test-product");
  await page.getByRole("button", {name: "Wix-Shop bearbeiten"}).click();
  await page.getByRole("button", {name: "Marke, Kategorie & Infos"}).click();
  const editor = page.getByRole("region", {name: "Wix Stammdatenbearbeitung"});
  await editor.getByLabel("Marke", {exact: true}).selectOption("brand-b");
  await editor.getByLabel("Hauptkategorie", {exact: true}).selectOption("cat-b");
  await editor.getByRole("article", {name: "Besetzung"}).getByRole("button", {name: "Als Kopie bearbeiten"}).click();
  const text = editor.getByLabel("Infoabschnitt Text", {exact: true});
  await text.fill("7-stimmig, flexibel besetzbar.");
  await page.getByRole("button", {name: "Shoptext & Sichtbarkeit"}).click();
  await expect(page.getByText("Nicht gespeicherte Änderungen verwerfen?")).toBeVisible();
  await page.getByRole("button", {name: "Im Editor bleiben"}).click();
  await expect(text).toHaveValue("7-stimmig, flexibel besetzbar.");
  const submit = editor.getByRole("button", {name: "Geprüften Stammdatenauftrag speichern"});
  const review = editor.getByLabel("Änderungen geprüft");
  await expect(submit).toBeDisabled();
  await review.check();
  await submit.click();
  await expect(editor.getByRole("alert")).toContainText("Wix metadata changed");
  await editor.getByRole("button", {name: "Wix-Stand neu laden"}).click();
  await expect(editor.getByText("Wix-Infoabschnitte wurden seit dem Entwurf geändert.")).toBeVisible();
  await expect(text).toHaveValue("7-stimmig, flexibel besetzbar.");
  await expect(submit).toBeDisabled();
  await editor.getByRole("button", {name: "Textentwürfe abgleichen"}).click();
  const second = editor.getByRole("article", {name: "Besetzung"});
  await second.filter({has: page.getByRole("button", {name: "Als Kopie bearbeiten"})}).getByRole("button", {name: "Verknüpfung lösen"}).click();
  await second.filter({has: page.getByLabel("Infoabschnitt Text", {exact: true})}).getByRole("button", {name: "Nach oben"}).click();
  await review.check();
  await submit.scrollIntoViewIfNeeded();
  await page.screenshot({path: info.outputPath("metadata-review.png"), fullPage: !info.project.name.includes("browserstack-mobile")});
  await submit.click();
  await expect(editor.getByRole("status")).toContainText("Stammdatenauftrag gespeichert");
  expect(writes).toBe(2);
  await page.reload();
  await page.getByRole("button", {name: "Wix-Shop bearbeiten"}).click();
  await page.getByRole("button", {name: "Marke, Kategorie & Infos"}).click();
  await expect(editor.getByRole("status")).toContainText("Stammdatenauftrag gespeichert");
  await expect(editor.getByLabel("Marke", {exact: true})).toBeDisabled();
  await expect(text).toHaveValue("7-stimmig, flexibel besetzbar.");
  await editor.getByRole("button", {name: "Status prüfen"}).click();
  await expect(editor.getByRole("status")).toContainText("Wix bestätigt");
  await expect(editor.getByRole("article", {name: "Neu in Wix"})).toBeVisible();
  await expect(editor.getByRole("article", {name: "Besetzung"})).toContainText("7-stimmig, flexibel besetzbar.");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
});
