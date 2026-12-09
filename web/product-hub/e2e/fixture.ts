import { readFile } from "node:fs/promises";
import { resolve, sep } from "node:path";
import { expect, test as base, type Page, type TestInfo } from "@playwright/test";

export { expect } from "@playwright/test";

// The cloud runner serves the already-built static application through
// Playwright's request interception. No tunnel to the office network, no
// backend, credentials, or live provider traffic. Specific test API routes
// registered afterwards take precedence over this fail-closed fallback.
const origin = "https://product-hub.invalid";
const root = resolve("dist");
const mime: Record<string, string> = {
  html: "text/html", js: "application/javascript", css: "text/css",
  json: "application/json", webmanifest: "application/manifest+json",
  svg: "image/svg+xml", png: "image/png", ico: "image/x-icon",
};

export const test = base.extend({
  page: async ({ page, baseURL }, runPage) => {
    if (baseURL?.startsWith(origin + "/")) {
      await page.route("**/*", async route => {
        const url = new URL(route.request().url());
        if (url.origin !== origin || !url.pathname.startsWith("/app/") || route.request().method() !== "GET") {
          return route.abort();
        }
        const path = url.pathname.slice(5);
        const ext = path.split(".").pop() ?? "";
        if (!mime[ext] && route.request().resourceType() !== "document") return route.abort();
        const file = resolve(root, mime[ext] ? path : "index.html");
        if (!file.startsWith(root + sep)) return route.abort();
        try {
          await route.fulfill({ body: await readFile(file), contentType: mime[ext] ?? mime.html });
        } catch {
          await route.fulfill({ status: 404, body: "Synthetic fixture not found" });
        }
      });
    }
    await runPage(page);
  },
});

export async function selectProductTab(page: Page, key: string, label: string | RegExp) {
  const mobile = page.getByLabel("Produktbereich", {exact: true});
  const desktop = page.getByRole("button", {name:label});
  await expect(mobile.or(desktop).filter({visible:true})).toBeVisible();
  if (await mobile.isVisible()) await mobile.selectOption(key);
  else await desktop.click();
  await expect(page).toHaveURL(new RegExp(`(?:[?&])tab=${key}(?:&|$)`));
}

// Android's remote Playwright connection does not emit a download event.
// Verify the real browser receives an actual nonempty Blob and named anchor
// click, without suppressing that click. Desktop still verifies the event.
// Device-filesystem completion is a separate manual Android acceptance gate.
export async function expectDownload(page: Page, info: TestInfo, click: () => Promise<void>, filename: string) {
  if (!info.project.name.includes("browserstack-mobile")) {
    const pending = page.waitForEvent("download");
    await click();
    expect((await pending).suggestedFilename()).toBe(filename);
    return;
  }
  expect(await page.evaluate(() => navigator.userAgent)).toContain("Android");
  const downloads = await page.evaluateHandle(() => {
    const records: {name: string; size: number}[] = [];
    const urls = new Map<string, number>();
    const create = URL.createObjectURL;
    const originalClick = HTMLAnchorElement.prototype.click;
    URL.createObjectURL = function (blob) {
      const url = create.call(URL, blob);
      if (blob instanceof Blob) urls.set(url, blob.size);
      return url;
    };
    HTMLAnchorElement.prototype.click = function () {
      if (this.download && urls.has(this.href)) records.push({name: this.download, size: urls.get(this.href)!});
      originalClick.call(this);
    };
    return {records, restore: () => { URL.createObjectURL = create; HTMLAnchorElement.prototype.click = originalClick; }};
  });
  try {
    await click();
    await expect.poll(() => downloads.evaluate(value => value.records)).toContainEqual({name: filename, size: expect.any(Number)});
    const size = await downloads.evaluate((value, expected) => value.records.find(record => record.name === expected)?.size ?? 0, filename);
    expect(size).toBeGreaterThan(0);
  } finally {
    await downloads.evaluate(value => value.restore());
    await downloads.dispose();
  }
}

export function providerLinksFixture(articles: {sku:string;part_id:string;variant_id:string}[] = [], shopStatus="not_checked") {
  const overview="https://manage.wix.com/dashboard/00000000-0000-0000-0000-000000000001/wix-stores/products";
  return {wix_identity:"mapped",wix_editor_url:overview+"/product/00000000-0000-0000-0000-000000000002",wix_overview_url:overview,
    shop_url:shopStatus==="confirmed_visible"?"https://shop.example/product-page/test":null,shop_status:shopStatus,
    sevdesk_app_url:articles.length?"https://my.sevdesk.de/":null,sevdesk_articles:articles};
}
