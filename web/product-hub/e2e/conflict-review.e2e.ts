import {expect,test} from "./fixture";
import type {ConflictAction,ConflictCaseDetail} from "../src/api/types";

test("Wix conflict rejects stale review and tracks confirmed catalog job",async({page},info)=>{
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  const at="2026-12-09T12:00:00Z";
  const detail:ConflictCaseDetail={id:"case",product_id:"product",variant_id:null,product_sku:"XW-TEST",product_name:"Cabernet",conflict_type:"TITLE_DRIFT",severity:"MEDIUM",status:"OPEN",priority_score:30,title:"Titelkonflikt",summary:null,detected_at:at,last_seen_at:at,snoozed_until:null,resolution_type:null,resolution_note:null,row_version:1,fields:[{id:"field",field_path:"name",selected_value:null,selected_source:null,resolution_type:null,status:"OPEN",observations:[{id:"hub",source:"hub",raw_value:"Cabernet",normalized_value:"cabernet",source_revision:null,observed_at:at},{id:"wix",source:"wix",raw_value:"Cabernet alt",normalized_value:"cabernet alt",source_revision:"1",observed_at:at}]}],actions:[]};
  let submits=0,checks=0,scans=0,decisions=0;
  await page.route("**/api/**",async route=>{
    const url=new URL(route.request().url());const path=url.pathname;
    if(path.endsWith("/advice")){await route.fulfill({json:{recommendation:"Wix als Quelle prüfen.",explanation:"",mapping_candidates:[],mapping_search_status:"not_mapping"}});return;}
    if(path.endsWith("/decision")){
      decisions++;expect(route.request().postDataJSON().expected_row_version).toBe(detail.row_version);
      expect(route.request().postDataJSON().resolution_type).toBe(decisions===1?"USE_WIX":"USE_HUB");
      detail.row_version++;detail.resolution_type=decisions===1?"USE_WIX":"USE_HUB";
      const action:ConflictAction={id:"action-"+decisions,channel:decisions===1?"hub":"wix",action_type:"UPDATE_FIELD",field_path:"name",before_value:decisions===1?"Cabernet":"Cabernet neu",after_value:decisions===1?"Cabernet alt":"Cabernet",selected:true,status:"PLANNED",outbox_event_id:null,error:null,verified_at:null};
      detail.actions=[action];await route.fulfill({json:detail});return;
    }
    if(path.endsWith("/preview")){await route.fulfill({json:detail.actions});return;}
    if(path.endsWith("/apply")){
      submits++;expect(route.request().postDataJSON().expected_row_version).toBe(detail.row_version);
      if(submits===1){await route.fulfill({status:409,json:{detail:"Wix changed since conflict review"}});return;}
      detail.row_version++;detail.status="PARTIALLY_RESOLVED";detail.actions[0].status="QUEUED";detail.actions[0].outbox_event_id="job";
      await route.fulfill({json:detail});return;
    }
    if(path.includes("/scan")&&route.request().method()==="POST"){
      scans++;detail.row_version++;detail.actions=[];detail.fields[0].observations[1].raw_value="Cabernet neu";await route.fulfill({json:{}});return;
    }
    if(path.endsWith("/wix-edit/recheck")){
      checks++;detail.status="RESOLVED";detail.row_version++;detail.actions[0].status="VERIFIED";await route.fulfill({json:{event_id:"job",state:"confirmed"}});return;
    }
    if(path.endsWith("/wix-edit")){await route.fulfill({json:{pending:{event_id:"job",state:"queued"}}});return;}
    if(path.endsWith("/case")){await route.fulfill({json:detail});return;}
    await route.fulfill({json:[]});
  });
  await page.goto("./conflicts/case");
  await page.getByRole("button",{name:"Wix-Wert in Hub übernehmen"}).click();
  const apply=page.getByRole("button",{name:"Ausgewählte Änderungen ausführen"});
  await expect(apply).toBeDisabled();
  await page.getByLabel("Ich bestätige die geprüfte Änderung.").check();await apply.click();
  await expect(page.getByRole("alert")).toContainText("Wix changed since conflict review");
  await expect(apply).toBeDisabled();
  await page.getByRole("button",{name:"Wix-Stand neu prüfen"}).click();
  await expect(page.getByText("Cabernet neu",{exact:true})).toBeVisible();
  await page.getByRole("button",{name:"Hub-Wert als Wix-Korrektur prüfen"}).click();
  await page.getByLabel("Ich bestätige die geprüfte Änderung.").check();
  await apply.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("conflict-review.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await apply.click();
  await expect(page.getByRole("button",{name:"Ausführung angestoßen – wartet auf Wix"})).toBeDisabled();
  await expect(page.getByRole("button",{name:"Wix-Wert in Hub übernehmen"})).toBeDisabled();
  await page.getByRole("button",{name:"Status prüfen"}).click();
  await expect(page.getByText("Ausgewählte Änderungen erfolgreich ausgeführt")).toBeVisible();
  expect(submits).toBe(2);expect(checks).toBe(1);expect(scans).toBe(1);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
