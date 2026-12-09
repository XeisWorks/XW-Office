import {expect,test} from "./fixture";

test("dashboard distinguishes missing worker, configuration and latest confirmed status",async({page},info)=>{
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  let reads=0;
  await page.route("**/api/**",async route=>{
    expect(route.request().method()).toBe("GET");
    if(new URL(route.request().url()).pathname.endsWith("/operations")){
      reads++;
      if(reads===3){await route.fulfill({status:503,json:{detail:"Unavailable"}});return;}
      const worker=reads===1?{state:"missing"}:{state:"online",at:"2026-12-09T12:00:00Z",build_sha:"a".repeat(40),last_scan_at:"2026-12-09T11:59:00Z",last_scan_success:true,apply:false};
      await route.fulfill({json:{build_sha:"a".repeat(40),database_revisions:["040_draft_submission"],catalog_worker:worker,configured:{wix:true,sevdesk:false,openai:true,gemini:false,onedrive:true,r2:true},features:{wix_write:false,sevdesk_projection:false,sevdesk_auto_correct:false,onboarding:false,asset_worker:false}}});
    }else await route.fulfill({json:{total_products:1,wix_ready:1,b2b_ready:0,print_ready:0,sevdesk_ready:0,missing_cover:0,open_improvements:0}});
  });
  await page.goto("./");
  const panel=page.getByRole("region",{name:"Betriebsstatus"});
  await expect(panel.getByText("Kein Heartbeat")).toBeVisible();
  await expect(panel.getByText("Konfiguration fehlt")).toHaveCount(2);
  await expect(panel.getByText("040_draft_submission")).toBeVisible();
  const refresh=panel.getByRole("button",{name:"Status aktualisieren"});
  await refresh.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("operations.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  await refresh.click();
  await expect(panel.getByText("Online",{exact:true})).toBeVisible();
  await expect(panel.getByText("Nur Quellprüfung")).toBeVisible();
  await refresh.click();
  await expect(panel.getByRole("alert")).toContainText("Betriebsstatus nicht verfügbar");
  await expect(panel.getByText("Online",{exact:true})).not.toBeVisible();
  expect(reads).toBe(3);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
