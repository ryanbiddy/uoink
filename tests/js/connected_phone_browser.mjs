import { createRequire } from "node:module";
import { existsSync, mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import assert from "node:assert/strict";
const { url, width, theme } = JSON.parse(readFileSync(0, "utf8"));
const { origin, hostname } = new URL(url);
assert.equal(hostname, "127.0.0.1");
const { chromium } = createRequire(import.meta.url)(process.env.UOINK_PLAYWRIGHT_PATH);
if (!existsSync(chromium.executablePath())) process.exit(77);
const browser = await chromium.launch({ headless: true, args: ["--disable-gpu"] });
try {
  const context = await browser.newContext({
    viewport: { width, height: width === 320 ? 640 : 844 }, colorScheme: theme,
    permissions: ["clipboard-read", "clipboard-write"], hasTouch: true,
  });
  const page = await context.newPage();
  const errors = [];
  page.setDefaultTimeout(5500);
  page.on("pageerror", e => errors.push(e.message));
  page.on("request", req => {
    if (!req.url().startsWith(origin + "/") || req.url().includes(new URL(url).hash.slice(1))) errors.push("Nonlocal request");
  });
  const shot = async name => {
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), name + " overflow");
    if (process.env.UOINK_QA_OUTPUT) {
      mkdirSync(process.env.UOINK_QA_OUTPUT, { recursive: true });
      await page.screenshot({path: join(process.env.UOINK_QA_OUTPUT, "phone-" + width + "-" + name + ".png")});
    }
  };
  await page.goto(url);
  const click = name => page.getByRole("button", {name, exact:true}).click();
  await shot("pair");
  if (width !== 320) await page.locator("#remember").check();
  await click("Connect this phone");
  await page.getByRole("searchbox").fill("lighthouse");
  await page.getByRole("searchbox").press("Enter");
  const title = page.getByRole("button", { name: /On the water/ });
  await title.waitFor();
  await title.locator(".excerpt mark").waitFor();
  assert.equal(await page.locator("#count").innerText(), "1 save");
  assert.equal(page.url(), origin + "/");
  await shot("results");
  assert.equal(await page.locator("#mode").getAttribute("data-state"),"connected");
  await page.getByRole("button",{name:"Clear search"}).click();
  assert.equal(await page.getByRole("searchbox").inputValue(),"");
  assert.equal(await page.evaluate(()=>document.activeElement.id),"words");
  await page.getByRole("searchbox").fill("lighthouse");
  await page.getByRole("searchbox").press("Enter");
  await page.locator(".excerpt mark").waitFor();
  await title.click();
  await page.locator("#reader").getByText("The river passed", {exact:false}).first().waitFor();
  await shot("passage");
  await click("Copy quote");
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  assert.ok(copied.includes("old lighthouse.") && copied.includes("0:34") && copied.includes("t=34s"));
  assert.ok(!copied.includes("held back"));
  await page.getByText("Plain <b>text</b> stays plain.", {exact:true}).waitFor({state:"attached"});
  assert.equal(await page.locator("article b").count(), 0);
  await page.waitForFunction(() => navigator.serviceWorker.controller);
  if (width === 320) {
    assert.equal(await page.getByRole("button", {name: "Keep text offline"}).count(), 0);
    assert.equal(await page.evaluate(() => localStorage.length), 0);
    await click("Remember this phone");
    assert.equal(await page.evaluate(() => localStorage.length), 1);
  }
  const save = page.locator("#offlineToggle");
  assert.equal(await save.getAttribute("data-kept"), "false");
  await click("Keep text offline");
  await page.getByRole("button", {name:"Remove offline copy"}).waitFor();
  assert.equal(await save.getAttribute("data-kept"), "true");
  await shot("kept");
  assert.deepEqual(await page.evaluate(async () => {
    const urls = [];
    for (const key of await caches.keys()) for (const req of await (await caches.open(key)).keys()) urls.push(new URL(req.url).pathname);
    return urls.sort();
  }), ["/", "/phone.css", "/phone.js"]);
  // Simulate an old kept copy. Reopening it online must refresh the saved words.
  await page.evaluate(() => new Promise((resolve, reject) => {
    const req = indexedDB.open("uoink.private.text", 1);
    req.onsuccess = () => {
      const db = req.result, tx = db.transaction("copies", "readwrite");
      const copies = tx.objectStore("copies"), first = copies.openCursor();
      first.onsuccess = () => {
        const cursor = first.result;
        const doc = cursor.value;
        doc.cues[0].text = "Outdated transcript.";
        cursor.update(doc);
      };
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onabort = () => reject(tx.error);
    };
  }));
  await click("Library");
  await title.click();
  await page.locator("#reader").getByText("The river passed", {exact:false}).first().waitFor();
  await context.setOffline(true);
  await page.reload();
  await title.waitFor();
  await title.click();
  await page.locator("#reader").getByText("The river passed", {exact:false}).first().waitFor();
  await shot("offline");
  await click("Remove offline copy");
  await click("Library");
  await page.getByText("No offline copies yet.").waitFor();
  await click("Forget phone");
  await click("Remove access and copies");
  await page.getByText("Connect your phone").waitFor();
  assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
