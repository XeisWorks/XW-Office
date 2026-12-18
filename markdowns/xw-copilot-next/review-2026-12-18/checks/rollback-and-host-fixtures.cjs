const fs = require("node:fs");
const path = require("node:path");
const { spawn, spawnSync } = require("node:child_process");
const { createRequire } = require("node:module");
const office = path.resolve(__dirname, "../../../..");
const repo = path.resolve(office, "../XW-Flow/outlook-addin");
fs.mkdirSync(path.join(office, ".tmp"), { recursive: true });
const dir = fs.mkdtempSync(path.join(office, ".tmp", "copilot-rollback-"));
const active = path.join(dir, "active");
const a = "1".repeat(40),
  b = "2".repeat(40);
function build(name, sha) {
  const out = path.join(dir, name);
  const run = spawnSync(
    process.execPath,
    [
      path.join(repo, "node_modules/vite/bin/vite.js"),
      "build",
      "--mode",
      "test",
      "--outDir",
      out,
    ],
    {
      cwd: repo,
      env: {
        ...process.env,
        RAILWAY_GIT_COMMIT_SHA: sha,
        VITE_XW_FLOW_API_URL: "",
        VITE_XW_FLOW_APP_URL: "https://flow.example.test",
        VITE_M365_CLIENT_ID: "",
        VITE_XW_COPILOT_PILOT: "0",
      },
      windowsHide: true,
      stdio: "ignore",
    }
  );
  if (run.status !== 0) throw Error("build failed");
  return out;
}
const v1 = build("v1", a),
  v2 = build("v2", b);
fs.cpSync(v1, active, { recursive: true });
const root = "http://127.0.0.1:5177";
let child;
async function start(staticRoot) {
  if (child)
    await new Promise((resolve) => {
      child.once("exit", resolve);
      child.kill();
    });
  child = spawn(
    process.env.XW_COPILOT_CADDY_EXE ||
      path.join(process.env.TEMP, "xw-copilot-caddy-2.11.9", "caddy.exe"),
    ["run", "--config", path.join(repo, "Caddyfile"), "--adapter", "caddyfile"],
    {
      env: { ...process.env, XW_COPILOT_STATIC_ROOT: staticRoot, PORT: "5177" },
      windowsHide: true,
      stdio: "ignore",
    }
  );
  for (let i = 0; i < 30; i++) {
    try {
      if ((await fetch(root + "/health")).ok) return;
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw Error("server startup failed");
}
async function check(expected) {
  const info = await fetch(root + "/build.json");
  if (
    (await info.json()).commit !== expected ||
    !info.headers.get("cache-control")?.includes("no-cache")
  )
    throw Error("build mismatch");
  const html = await fetch(root);
  const asset = (await html.text()).match(/\/assets\/index-[^" ]+\.js/)?.[0];
  const res = await fetch(root + asset);
  if (!res.ok || !res.headers.get("cache-control")?.includes("immutable"))
    throw Error("asset mismatch");
  console.log("PASS", expected.slice(0, 12), asset);
  return asset;
}
(async () => {
  await start(active);
  const first = await check(a);
  fs.cpSync(v2, active, { recursive: true, force: true });
  const second = await check(b);
  if (first === second || !(await fetch(root + first)).ok)
    throw Error("hash/old asset check failed");
  fs.cpSync(v1, active, { recursive: true, force: true });
  if ((await check(a)) !== first) throw Error("rollback failed");
  console.log(
    "PASS same-origin build update and rollback with retained hashed assets"
  );
  await start(v2);
  await check(b);
  const removed = await fetch(root + first);
  if (removed.status !== 404)
    throw Error("old asset incorrectly served by SPA fallback");
  await start(v1);
  await check(a);
  console.log(
    "PASS clean release swap, absent asset returns 404, rollback restores original hash"
  );
  const { chromium } = createRequire(path.join(repo, "package.json"))(
    "playwright"
  );
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({
      viewport: { width: 320, height: 640 },
    });
    await page.addInitScript(() =>
      Object.assign(window, {
        Office: {
          onReady: async () => ({ host: "Outlook" }),
          context: {
            mailbox: {
              userProfile: { emailAddress: "office@example.test" },
              item: {
                itemId: "demo",
                internetMessageId: "<demo@example.test>",
                subject: "Synthetic",
                from: { emailAddress: "customer@example.test" },
                body: {
                  getAsync: (_, cb) =>
                    cb({ status: "succeeded", value: "Synthetische Anfrage" }),
                },
              },
            },
          },
        },
      })
    );
    await page.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.hostname !== "127.0.0.1") return route.abort();
      if (url.pathname.endsWith("/auth/me"))
        return route.fulfill({
          json: {
            authenticated: true,
            auth_enabled: true,
            email: "office@example.test",
          },
        });
      if (url.pathname.endsWith("/translate"))
        return route.fulfill({
          json: { translated: false, detected_source_language: "de" },
        });
      if (url.pathname.endsWith("/mail-templates"))
        return route.fulfill({ json: [] });
      if (url.pathname.startsWith("/api/")) return route.fulfill({ json: {} });
      return route.continue();
    });
    await page.goto(root + "/?layout=pilot");
    await page.locator("#reply-draft").fill("Unfertige Testeingabe");
    await page.getByRole("tab", { name: "Einstellungen" }).click();
    if (!(await page.locator("#build-info").isVisible())) await page.locator("summary").filter({ hasText: "Diagnose & Version" }).click();
    await page.waitForFunction(() =>
      document.querySelector("#build-info").textContent.includes("111111111111")
    );
    await page.getByRole("tab", { name: "Antwort" }).click();
    await start(v2);
    await page.getByRole("tab", { name: "Einstellungen" }).click();
    if (!(await page.locator("#build-info").isVisible())) await page.locator("summary").filter({ hasText: "Diagnose & Version" }).click();
    await page.waitForFunction(() =>
      document
        .querySelector("#build-info")
        .textContent.includes("Update verfügbar")
    );
    if (
      !(await page.locator("#build-reload").isDisabled()) ||
      (await page.locator("#reply-draft").inputValue()) !==
        "Unfertige Testeingabe"
    )
      throw Error("dirty draft not protected");
    await page.getByRole("tab", { name: "Antwort" }).click();
    await page.locator("#reply-draft").fill("");
    await page.getByRole("tab", { name: "Einstellungen" }).click();
    if (!(await page.locator("#build-info").isVisible())) await page.locator("summary").filter({ hasText: "Diagnose & Version" }).click();
    await page.locator("#build-reload").click();
    await page.waitForLoadState("domcontentloaded");
    await page.getByRole("tab", { name: "Einstellungen" }).click();
    if (!(await page.locator("#build-info").isVisible())) await page.locator("summary").filter({ hasText: "Diagnose & Version" }).click();
    await page.waitForFunction(() =>
      document.querySelector("#build-info").textContent.includes("222222222222")
    );
    await page.getByRole("tab", { name: "Antwort" }).click();
    await start(v1);
    await page.getByRole("tab", { name: "Einstellungen" }).click();
    if (!(await page.locator("#build-info").isVisible())) await page.locator("summary").filter({ hasText: "Diagnose & Version" }).click();
    await page.waitForFunction(() =>
      document
        .querySelector("#build-info")
        .textContent.includes("Update verfügbar")
    );
    await page.locator("#build-reload").click();
    await page.waitForLoadState("domcontentloaded");
    await page.getByRole("tab", { name: "Einstellungen" }).click();
    if (!(await page.locator("#build-info").isVisible())) await page.locator("summary").filter({ hasText: "Diagnose & Version" }).click();
    await page.waitForFunction(() =>
      document.querySelector("#build-info").textContent.includes("111111111111")
    );
    console.log(
      "PASS browser input protected, stable URL reload v2 and rollback reload v1"
    );
    for (const scale of [1, 1.25, 1.5, 2]) {
      const context = await browser.newContext({
        viewport: { width: 320, height: 480 },
        deviceScaleFactor: scale,
        colorScheme: "dark",
      });
      const dpiPage = await context.newPage();
      await dpiPage.addInitScript(() =>
        Object.assign(window, {
          Office: {
            onReady: async () => ({ host: "Outlook" }),
            context: {
              mailbox: {
                userProfile: { emailAddress: "office@example.test" },
                item: {
                  itemId: "demo",
                  internetMessageId: "<demo@example.test>",
                  subject: "Synthetic",
                  from: { emailAddress: "customer@example.test" },
                  body: {
                    getAsync: (_, cb) =>
                      cb({ status: "succeeded", value: "Synthetic" }),
                  },
                },
              },
            },
          },
        })
      );
      await dpiPage.route("**/*", (route) => {
        const url = new URL(route.request().url());
        if (url.hostname !== "127.0.0.1") return route.abort();
        if (url.pathname.endsWith("/auth/me"))
          return route.fulfill({
            json: {
              authenticated: true,
              auth_enabled: true,
              email: "office@example.test",
            },
          });
        if (url.pathname.endsWith("/translate"))
          return route.fulfill({
            json: { translated: false, detected_source_language: "de" },
          });
        if (url.pathname.endsWith("/mail-templates"))
          return route.fulfill({ json: [] });
        if (url.pathname.startsWith("/api/"))
          return route.fulfill({ json: {} });
        return route.continue();
      });
      await dpiPage.goto(root + "/?layout=pilot");
      const metrics = await dpiPage.locator("main.content").evaluate((el) => ({
        overflow: el.scrollWidth > el.clientWidth,
        footer:
          document.querySelector("#apply-reply").getBoundingClientRect()
            .bottom <= innerHeight,
        dpr: devicePixelRatio,
      }));
      if (metrics.overflow || !metrics.footer || metrics.dpr !== scale)
        throw Error("DPI bounds failed");
      await dpiPage.getByRole("tab", { name: "Antwort" }).focus();
      await dpiPage.keyboard.press("End");
      await dpiPage.getByRole("tabpanel", { name: "Einstellungen" }).waitFor();
      await dpiPage.keyboard.press("Home");
      await dpiPage.getByRole("tabpanel", { name: "Antwort" }).waitFor();
      if (!(await dpiPage.getByRole("tab", { name: "Antwort" }).evaluate(el => el === document.activeElement)))
        throw Error("keyboard focus did not return to answer tab");
      console.log(
        "PASS emulated DPR",
        scale,
        "no overflow, footer, keyboard navigation"
      );
      if (scale === 2)
        await dpiPage.screenshot({ path: path.join(dir, "dpi200.png") });
      await context.close();
    }
    const shared = await browser.newContext();
    await shared.addInitScript(() => {
      const key = new URLSearchParams(location.search).get("window") || "A";
      let callback = () => {},
        registrations = 0;
      const writes = [];
      const mailbox = {
        userProfile: { emailAddress: "office@example.test" },
        item: {
          itemId: key,
          internetMessageId: `<${key}@example.test>`,
          subject: key,
          from: { emailAddress: "customer@example.test" },
          body: {
            getAsync: (_, cb) =>
              cb({ status: "succeeded", value: "Synthetic" }),
          },
          displayReplyFormAsync: (v, cb) => {
            writes.push(v);
            cb({ status: "succeeded" });
          },
        },
        addHandlerAsync: (_, handler, cb) => {
          registrations++;
          callback = handler;
          cb({ status: "succeeded" });
        },
      };
      if (key === "C")
        mailbox.item.getSharedPropertiesAsync = (cb) =>
          cb({
            status: "succeeded",
            value: { targetMailbox: "shared@example.test" },
          });
      Object.assign(window, {
        Office: {
          onReady: async () => ({ host: "Outlook" }),
          context: { mailbox },
        },
        fixture: {
          writes,
          registrations: () => registrations,
          clear: () => {
            mailbox.item = null;
            callback();
          },
        },
      });
    });
    await shared.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.hostname !== "127.0.0.1") return route.abort();
      if (url.pathname.endsWith("/auth/me"))
        return route.fulfill({
          json: {
            authenticated: true,
            auth_enabled: true,
            email: "office@example.test",
          },
        });
      if (url.pathname.endsWith("/translate")) {
        if (route.request().postDataJSON().source_language === "fr") {
          return route.fulfill({
            json: {
              translated: true,
              detected_source_language: "fr",
              translated_text: "Synthetische Lesefassung",
            },
          });
        }
        return route.fulfill({
          json: { translated: false, detected_source_language: "de" },
        });
      }
      if (url.pathname.endsWith("/replies/prepare"))
        return route.fulfill({
          json: {
            draft_text: "Antwort " + route.request().postDataJSON().subject,
            analysis: { detected_language: "de" },
            quality: { passed: true, issues: [] },
          },
        });
      if (url.pathname.endsWith("/replies/check"))
        return route.fulfill({ json: { passed: true, issues: [] } });
      if (url.pathname.endsWith("/mail-templates"))
        return route.fulfill({ json: [] });
      if (url.pathname.startsWith("/api/")) return route.fulfill({ json: {} });
      return route.continue();
    });
    const windows = await Promise.all(
      ["A", "B"].map(async (key) => {
        const p = await shared.newPage();
        await p.goto(root + "/?layout=pilot&window=" + key);
        await p.locator("#generate-reply").click();
        await p.waitForFunction(
          () => document.querySelector("#reply-draft").value.length > 0
        );
        return p;
      })
    );
    await windows[0].locator("#reply-language").selectOption("fr");
    await windows[0].waitForFunction(
      () =>
        document.querySelector("#incoming-translation").textContent ===
        "Synthetische Lesefassung"
    );
    if ((await windows[0].locator("#reply-draft").inputValue()) !== "Antwort A")
      throw Error("manual source changed reply draft");
    console.log(
      "PASS manual source language updates reading translation and preserves draft"
    );
    await windows[0].evaluate(() => window.fixture.clear());
    if (!(await windows[0].locator("#apply-reply").isDisabled()))
      throw Error("window A stale item accepted");
    await windows[1].locator("#apply-reply").click();
    await windows[1].waitForFunction(() => window.fixture.writes.length === 1);
    const states = await Promise.all(
      windows.map((p) =>
        p.evaluate(() => ({
          writes: window.fixture.writes,
          registrations: window.fixture.registrations(),
        }))
      )
    );
    if (
      states[0].writes.length ||
      states[1].writes[0] !== "Antwort B" ||
      states.some((s) => s.registrations !== 1)
    )
      throw Error("window isolation failed");
    console.log(
      "PASS two synthetic windows, one registration each, no-item clears A, only B writes"
    );
    const sharedMailbox = await shared.newPage();
    await sharedMailbox.goto(root + "/?layout=pilot&window=C");
    await sharedMailbox.waitForFunction(() =>
      document
        .querySelector("#reply-meta")
        .textContent.includes("OUTLOOK_SHARED_MAILBOX_UNVERIFIED")
    );
    if (
      !(await sharedMailbox.locator("#generate-reply").isDisabled()) ||
      !(await sharedMailbox.locator("#apply-reply").isDisabled())
    )
      throw Error("delegated case not blocked");
    console.log("PASS shared/delegated Office.js fixture remains disabled");
    await sharedMailbox.route(
      "**/api/v1/business-actions/diagnostics",
      (route) => route.abort()
    );
    await sharedMailbox.getByRole("tab", { name: "Einstellungen" }).click();
    await sharedMailbox.locator("summary").filter({ hasText: "Diagnose & Version" }).click();
    await sharedMailbox
      .getByRole("button", { name: "Integrationen prüfen" })
      .click();
    await sharedMailbox.waitForFunction(() =>
      document
        .querySelector("#deps-text")
        .textContent.includes("Diagnose nicht verfügbar")
    );
    console.log("PASS offline integration diagnosis fails safely");
    await shared.close();
  } finally {
    await browser.close();
  }
})()
  .catch((err) => {
    console.error(err.message);
    process.exitCode = 1;
  })
  .finally(() => child?.kill());
