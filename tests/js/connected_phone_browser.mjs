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
async function exercise() {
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
  if (width === 414) {
    // Losing IndexedDB during claim must not consume a one-use link with no key left.
    await page.evaluate(() => {
      const previous = indexedDB.open.bind(indexedDB);
      indexedDB.open = (...args) => {
        indexedDB.open = previous;
        throw new DOMException("Cannot clear previous offline copies", "InvalidStateError");
      };
    });
  }
  await click("Connect this phone");
  if (width === 414) {
    await page.locator("#library").waitFor();
    await page.reload();
    await page.locator("#library").waitFor();
    await page.getByRole("button", {name:/On the water/}).click();
    await page.getByRole("button", {name:"Remember this phone"}).waitFor();
    await click("Remember this phone");
    await page.getByRole("button", {name:"Keep text offline"}).waitFor();
    await click("Library");
    await click("Forget phone");
    await click("Remove access and copies");
    await page.locator("#pair").waitFor();
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
    assert.deepEqual(errors, []);
    return;
  }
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
  if (width === 768) {
    // A private proxy error on a save with no offline copy needs its own remedy.
    await page.evaluate(() => {
      const fetchOriginal = window.fetch;
      window.fetch = (url, init) => {
        if (url !== "/api/read") return fetchOriginal(url, init);
        window.fetch = fetchOriginal;
        return fetchOriginal(url, {...init, headers:{...init.headers, "X-Omit-Test-Identity":"yes"}});
      };
    });
    const refusal = page.waitForResponse(r => r.url() === origin + "/api/read" && r.status() === 403);
    await title.click();
    assert.equal((await (await refusal).json()).code, "private_only");
    await page.waitForFunction(() => document.querySelector("#notice").textContent.length > 0);
    assert.match(await page.locator("#notice").innerText(), /private Tailscale connection/);
    assert.equal(await page.evaluate(() => localStorage.length), 1);
  }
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
    await page.getByRole("button", {name:"Keep text offline"}).waitFor();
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
  if (width === 390) {
    // The cached copy cannot be removed when IndexedDB rejects a delete.
    await page.evaluate(() => {
      const fetchOriginal = window.fetch;
      window.fetch = (url, init) => {
        if (url !== "/api/read") return fetchOriginal(url, init);
        window.fetch = fetchOriginal;
        const previous = indexedDB.open.bind(indexedDB);
        indexedDB.open = (...args) => {
          indexedDB.open = previous;
          throw new DOMException("Storage unavailable", "InvalidStateError");
        };
        return Response.json({ok:false, code:"item_missing", error:"That save was hidden or removed. Search again."}, {status:404});
      };
    });
    const refresh = page.waitForResponse(r => r.url() === origin + "/api/search" && r.status() === 200);
    await title.click();
    await refresh;
    await title.waitFor();
    assert.match(await page.locator("#notice").innerText(), /Clear site data/);
    assert.ok(await page.locator("#reader").isHidden());
  }
  await title.click();
  await page.locator("#reader").getByText("The river passed", {exact:false}).first().waitFor();
  if (width === 768) {
    await context.addCookies([{ name:"sleeping", value:"1", url:origin }]);
    await page.reload({timeout:8000});
    await title.waitFor();
    await context.clearCookies();
    // A temporary Serve identity failure cannot revoke a valid key or its kept text.
    await page.evaluate(() => {
      const original = window.fetch;
      window.fetch = (url, init) => {
        if (url !== "/api/search") return original(url, init);
        window.fetch = original;
        return original(url, {...init, headers:{...init.headers, "X-Omit-Test-Identity":"yes"}});
      };
    });
    const withoutIdentity = page.waitForResponse(r => r.url() === origin + "/api/search" && r.status() === 403);
    await page.getByRole("searchbox").press("Enter");
    const refusal = await withoutIdentity;
    assert.equal((await refusal.json()).code, "private_only");
    await page.locator('#mode[data-state="offline"]').waitFor();
    await title.waitFor();
    assert.equal(await page.evaluate(() => localStorage.length), 1);
    await click("Try computer");
    await page.locator('#mode[data-state="connected"]').waitFor();
    await title.waitFor();
    // The real 503 body is pinned separately in test_connected_interruptions.
    await page.evaluate(() => {
      const original = window.fetch;
      window.fetch = (url, init) => {
        if (url !== "/api/read") return original(url, init);
        window.fetch = original;
        return Response.json({ok:false, code:"paused", error:"Sharing is paused."}, {status:503});
      };
    });
    await title.click();
    await page.locator('#mode[data-state="offline"]').waitFor();
    await page.locator("#reader").getByText("The river passed", {exact:false}).first().waitFor();
    assert.equal(await page.evaluate(() => localStorage.length), 1);
  } else {
    // Keep the real deadline and the browser's AbortError, whose code is numeric.
    await click("Library");
    await page.evaluate(action => {
      const original = window.fetch;
      window.fetch = (url, init) => {
        if (url !== "/api/" + action) return original(url, init);
        window.fetch = original;
        return new Promise((resolve, reject) => {
          init.signal.addEventListener("abort", () => reject(init.signal.reason), { once:true });
        });
      };
    }, width === 320 ? "search" : "read");
    if (width === 320) await page.getByRole("searchbox").press("Enter");
    else await title.click();
    await page.locator('#mode[data-state="offline"]').waitFor({timeout:19500});
    if (width === 320) await title.click();
    await page.locator("#reader").getByText("The river passed", {exact:false}).first().waitFor();
    await shot("timeout");
  }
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
}
try {
  await exercise();
} finally {
  await browser.close();
}
