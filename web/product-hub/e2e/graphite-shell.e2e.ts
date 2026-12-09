import {expect,test} from "./fixture";

test("Graphite Brass shell has readable tokens, keyboard focus and compact navigation",async({page},info)=>{
  await page.addInitScript(()=>localStorage.setItem("xw_product_hub_token","synthetic"));
  await page.route("**/api/**",async route=>{
    if(new URL(route.request().url()).pathname.endsWith("/operations"))await route.fulfill({json:{build_sha:"a".repeat(40),database_revisions:["040_draft_submission"],catalog_worker:{state:"missing"},configured:{},features:{}}});
    else await route.fulfill({json:{total_products:148,wix_ready:126,b2b_ready:94,print_ready:117,sevdesk_ready:108,missing_cover:8,open_improvements:12}});
  });
  await page.goto("./");
  await expect(page.getByRole("heading",{name:"Dashboard"})).toBeVisible();
  const results=await page.evaluate(()=>{
    const style=getComputedStyle(document.documentElement);
    const rgb=(key:string)=>{const value=style.getPropertyValue(key).trim();return [1,3,5].map(i=>parseInt(value.slice(i,i+2),16)/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4);};
    const luminance=(key:string)=>rgb(key).reduce((n,v,i)=>n+v*[0.2126,0.7152,0.0722][i],0);
    const ratio=(a:string,b:string)=>{const vals=[luminance(a),luminance(b)].sort((x,y)=>y-x);return (vals[0]+0.05)/(vals[1]+0.05);};
    return {scheme:style.colorScheme, background:getComputedStyle(document.body).backgroundColor,
      contrast:[ratio("--color-text","--color-bg"),ratio("--color-muted","--color-surface"),ratio("--color-brand","--color-surface"),ratio("--color-on-brand","--color-brand"),ratio("--color-ok-text","--color-ok-bg"),ratio("--color-warn-text","--color-warn-bg"),ratio("--color-bad-text","--color-bad-bg")]};
  });
  expect(results.scheme).toBe("dark");expect(results.background).toBe("rgb(23, 25, 29)");
  expect(Math.min(...results.contrast)).toBeGreaterThanOrEqual(4.5);
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link",{name:"Dashboard"})).toBeFocused();
  expect(await page.getByRole("link",{name:"Dashboard"}).evaluate(el=>getComputedStyle(el).outlineStyle)).not.toBe("none");
  await page.keyboard.press("Tab");await expect(page.getByRole("link",{name:"Produkte",exact:true})).toBeFocused();
  await page.screenshot({path:info.outputPath("graphite-shell.png"),fullPage:!info.project.name.includes("browserstack-mobile")});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth)).toBe(true);
});
