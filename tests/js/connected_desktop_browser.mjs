// Connected library on the desktop dashboard: Settings > Manage devices and
// Library > Connected library. Offline, isolated and synthetic. The shipped
// dashboard and scripts run in Chromium; /workbench replies come from a fake
// that follows uoink_core/workbench.py, connected.py and connected_store.py.
// Optional stdin JSON {documents: {item_id: read() reply}} swaps in documents
// produced by the real Catalog (see tests/test_connected_desktop.py).
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { existsSync, readFileSync, mkdirSync } from "node:fs";
import { resolve, basename, join } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
let playwright;
try {
  playwright = require(process.env.UOINK_PLAYWRIGHT_PATH || "playwright");
} catch (error) {
  if (error.code !== "MODULE_NOT_FOUND") throw error;
  console.log("SKIP connected desktop browser: Playwright is not installed.");
  process.exit(77);
}
if (!existsSync(playwright.chromium.executablePath())) {
  console.log("SKIP connected desktop browser: Chromium is not installed.");
  process.exit(77);
}
let input = {};
try {
  const raw = process.stdin.isTTY ? "" : readFileSync(0, "utf8").trim();
  if (raw) input = JSON.parse(raw);
} catch (error) {
  console.error("Invalid stdin JSON: " + error.message);
  process.exit(2);
}
const root = fileURLToPath(new URL("../../", import.meta.url));
const out = process.env.UOINK_QA_OUTPUT || resolve(root, "_scratch/connected-desktop-qa");
mkdirSync(out, { recursive: true });
const source = readFileSync(resolve(root, "assets/dashboard/index.html"), "utf8");
const html = source.slice(0, source.indexOf("    init().catch(")) + "</script></body></html>";
// UOINK_CONNECTED_BASE=1 checks the revision before connected-library.js:
// both buttons exist, but neither tool opens.
const base = process.env.UOINK_CONNECTED_BASE === "1";

// Loopback is a secure context, like the real dashboard. Every request is
// answered by the route below. Nothing listens on this port.
const ORIGIN = "http://127.0.0.1:" + (process.env.UOINK_ISOLATED_PORT || "18139");
const HERE = input.device || "a".repeat(32), PEER = "b".repeat(32);
const ADDRESS = "https://desk.tail1234.ts.net:8443";
const OTHER = "https://laptop.tail1234.ts.net:8443";
const CODE = "Q".repeat(20) + "invitationSecret" + "z".repeat(7);
const JOIN_CODE = "J".repeat(43);
const VIDEO = "abcdefghijk";
const HOSTILE = '<img src=x onerror="window.__owned=1">Harbor <b>notes</b>';
const thumbSize = 300000, videoSize = 900 * 1024 * 1024, audioSize = 600000;

function documents() {
  const docs = {
    [VIDEO]: {
      item_id: VIDEO, device: HERE, title: "On the water", channel: "Sample", kind: "video",
      saved: "2026-11-12T03:00:00Z", url: "https://www.youtube.com/watch?v=" + VIDEO,
      completeness: "complete", missing: [], hidden: false, body: "",
      cues: [
        { start: 3, end: 8, text: "Morning on the bay." },
        { start: 34.7, end: 40, text: "The river passed the old lighthouse." },
        ...Array.from({ length: 70 }, (_, i) => ({ start: 60 + i * 5, end: 64 + i * 5, text: "Tide line " + (i + 1) + "." })),
      ],
      comments: [{ id: "c1", text: "How long is this river?", parent: null },
        { id: "c2", text: "About 40 miles.", parent: "c1" }],
      media: [
        { key: "1".repeat(32), label: "Thumbnail", mime: "image/jpeg", size: thumbSize, device: HERE },
        { key: "2".repeat(32), label: "Video", mime: "video/mp4", size: videoSize, device: HERE },
      ],
      shelves: ["Water"], notes: [], pins: [{ seconds: 34, note: "" }],
    },
    note_42: {
      item_id: "note_42", device: PEER, title: HOSTILE, channel: "Notes", kind: "note",
      saved: "2026-11-13T03:00:00Z", url: null, completeness: "partial", missing: ["comments"], hidden: false,
      body: "Check the old chart.\n\nThe <script>alert(1)</script> stays text.", cues: [], comments: [],
      media: [{ key: "3".repeat(32), label: "Audio", mime: "audio/mp4", size: audioSize, device: PEER }],
      shelves: ["Notes"], notes: [], pins: [],
    },
  };
  for (let i = 1; i <= 30; i++) {
    const id = "harbor_" + String(i).padStart(2, "0");
    docs[id] = { item_id: id, device: i % 2 ? HERE : PEER, title: "Harbor log " + i, channel: "Port", kind: "article",
      saved: "2026-10-" + String(i).padStart(2, "0") + "T00:00:00Z", url: "https://example.org/harbor/" + i,
      completeness: "complete", missing: [], hidden: false, body: "Ships at anchor. Entry " + i + ".",
      cues: [], comments: [], media: [], shelves: ["Harbor"], notes: [], pins: [] };
  }
  return docs;
}

function backend(only) {
  const docs = only || documents();
  const s = { exists: false, cfg: {}, port: null, invitation: null, refreshing: 0, last: {}, warning: null,
    busyOnce: new Set(), offlinePeer: false, mediaDelay: 0, calls: [], noteSeq: 0 };
  const status = () => {
    const peer = s.cfg.peer;
    return { enabled: !!s.port, address: s.cfg.address ?? null, port: s.port, configured: !!Object.keys(s.cfg).length,
      paused: !!s.cfg.paused, device: s.cfg.device ?? null, paired: !!peer, computer: peer ? peer.address : null,
      phone: !!s.cfg.phone, refreshing: s.refreshing > 0, last: s.last, warning: s.warning,
      pending_computer: !!peer?.pending, disconnecting: !!s.cfg.disconnecting, warning_code: s.warningCode ?? null };
  };
  const fail = (error, code = "invalid_request") => { throw Object.assign(new Error(error), { code }); };
  const require_ = (ok, error, code) => { if (!ok) fail(error || "Invalid connected library request.", code); };
  const summary = (d) => {
    const { body, cues, comments, media, notes, pins, ...rest } = d;
    return { ...rest, cue_count: cues.length, comment_count: comments.length, note_count: notes.length, media_count: media.length };
  };
  const words = (d) => [d.title, d.channel, d.body, ...d.shelves, ...d.cues.map(c => c.text),
    ...d.notes.map(n => n.text), ...d.comments.map(c => c.text), ...d.pins.map(p => p.note)].join("\n").toLowerCase();
  const key = (url) => { try { const u = new URL(url); return u.hostname.replace(/^www\./, "") + u.pathname + (u.searchParams.get("v") || ""); } catch { return ""; } };
  const allowed = { status: [], enable: ["address", "confirm", "clear"], disable: ["confirm"], pause: [], resume: [],
    invite: ["kind"], join: ["link", "confirm"], sync: [], revoke_phone: [],
    search: ["query", "url", "shelf", "hidden", "limit", "offset"], read: ["item_id"],
    edit: ["item_id", "operation", "value"], media: ["item_id", "device", "key", "offset"] };
  function manage(action, p) {
    require_(action in allowed && Object.keys(p).every(k => allowed[action].includes(k)));
    if (!s.exists) {
      if (action === "status") return { enabled: false, paired: false, phone: false, port: null };
      require_(action === "enable", "Turn on the connected library first.", "disabled");
      s.exists = true;
    }
    if (action === "status") {
      if (s.starting) { s.starting = false; return { ...status(), refreshing: false }; }
      if (s.refreshing > 0 && --s.refreshing === 0) s.last = { indexed: 3, skipped: ["harbor_09"], online: true, received: 5, at: 1765700000 };
      return status();
    }
    if (action === "enable") {
      require_(/^https:\/\/[a-z0-9-]+\.[a-z0-9-]+\.ts\.net(:8443)?$/.test(p.address || ""), "Use your private https://computer.network.ts.net:8443 address.", "invalid_address");
      require_(p.confirm === true);
      require_(!Object.keys(s.cfg).length, "Resume the existing private reader instead.", "already_configured");
      require_(!s.stale || p.clear === true, "Old connected copies remain.", "stale_copies");
      s.cfg = { device: HERE, address: p.address }; s.port = 5386;
      if (s.stale) { s.stale = false; return { ...status(), archive: "my-edits-recovered-01234567.jsonl" }; }
      return status();
    }
    if (["disable", "pause", "resume"].includes(action)) {
      require_(!s.cfg.disconnecting || action === "disable", "Finish disconnecting.", "disconnect_pending");
      if (s.warningCode === "pairing_unreadable" && action === "resume") {
        s.cfg = { device: HERE, address: ADDRESS };
        s.warningCode = null;
      }
      require_(Object.keys(s.cfg).length, "Connect this library first.", "disabled");
      if (action === "resume") { delete s.cfg.paused; s.port = 5386; s.warning = null; return status(); }
      if (action === "disable") require_(p.confirm === true, "Confirm disconnecting and removing the connected copies.");
      s.cfg.paused = true; s.port = null; s.invitation = null;
      if (action === "pause") return status();
      if (s.disconnectFailure) {
        if (s.disconnectFailure === "identity") {
          s.cfg.disconnecting = true;
          s.warningCode = "disconnect_pending";
          s.warning = "Disconnecting was interrupted. Choose Disconnect again to finish.";
        }
        s.disconnectFailure = null;
        fail("Could not finish.", "operation_failed");
      }
      s.cfg = {}; s.last = {}; s.warning = null; s.warningCode = null;
      return { ...status(), archive: "my-edits-" + HERE + ".jsonl" };
    }
    if (action === "revoke_phone") {
      require_(Object.keys(s.cfg).length, "Connect this library first.", "disabled");
      s.cfg.phone = null; s.invitation = null; return status();
    }
    if (["search", "read", "edit"].includes(action)) {
      require_(Object.keys(s.cfg).length, "Connect this library first.", "disabled");
      if (action === "search") {
        if (s.busyOnce.has("search")) { s.busyOnce.delete("search"); fail("Other checks are running. Try again shortly.", "busy"); }
        const { query = "", url, shelf, hidden = false, limit = 40, offset = 0 } = p;
        require_(typeof query === "string" && query.length <= 300 && Number.isInteger(limit) && limit >= 1 && limit <= 100 && Number.isInteger(offset) && offset >= 0);
        require_(shelf === undefined || shelf === null || (typeof shelf === "string" && shelf.length <= 64));
        require_(url === undefined || url === null || (typeof url === "string" && key(url)));
        const terms = [...new Set(query.toLowerCase().split(/\s+/).filter(Boolean))];
        require_(terms.length <= 20, "Use at most 20 search words.");
        const found = Object.values(docs).filter(d => d.hidden === hidden && (url == null || key(d.url || "") === key(url))
          && terms.every(t => words(d).includes(t)) && (!shelf || d.shelves.some(x => x.toLowerCase() === shelf.toLowerCase())))
          .sort((a, b) => b.saved.localeCompare(a.saved) || a.item_id.localeCompare(b.item_id));
        const items = found.slice(offset, offset + limit).map(d => {
          const row = summary(d);
          const cue = terms.length && d.cues.find(c => terms.every(t => c.text.toLowerCase().includes(t)));
          if (cue) row.passage = { text: cue.text.slice(0, 400), start: cue.start };
          return row;
        });
        return { items, total: found.length, offset, has_more: offset + items.length < found.length };
      }
      const d = docs[p.item_id];
      if (action === "read") {
        require_(d && !d.hidden, "That save is unavailable.", "item_missing");
        return structuredClone(d);
      }
      const { operation: op, value } = p;
      require_(d && (op === "restore" || !d.hidden), "That save is unavailable.", "item_missing");
      if (op === "add_shelf" || op === "remove_shelf") {
        require_(typeof value === "string" && value.trim(), "Enter a valid shelf name.");
        const name = value.trim();
        d.shelves = d.shelves.filter(x => x.toLowerCase() !== name.toLowerCase());
        if (op === "add_shelf") d.shelves.push(name);
      } else if (op === "pin" || op === "unpin") {
        require_(Number.isInteger(value) && value >= 0 && value < 1e8);
        d.pins = d.pins.filter(x => x.seconds !== value);
        if (op === "pin") d.pins.push({ seconds: value, note: "" });
        d.pins.sort((a, b) => a.seconds - b.seconds);
      } else if (op === "note") {
        require_(typeof value === "string" && value.trim() && value.length <= 16000);
        d.notes.push({ id: (++s.noteSeq).toString(16).padStart(32, "0"), text: value });
      } else if (op === "change_note" || op === "remove_note") {
        require_(value && /^[0-9a-f]{32}$/.test(value.id) && d.notes.some(n => n.id === value.id));
        if (op === "remove_note") d.notes = d.notes.filter(n => n.id !== value.id);
        else { require_(typeof value.text === "string" && value.text.trim()); d.notes.find(n => n.id === value.id).text = value.text; }
      } else if (op === "hide" || op === "restore") {
        require_(value === true);
        d.hidden = op === "hide";
      } else fail("Invalid connected library request.");
      return { item_id: p.item_id, updated: true };
    }
    require_(s.port, "Enable the connected library first.", "disabled");
    if (action === "invite") {
      require_(["computer", "phone"].includes(p.kind));
      require_(p.kind === "phone" || !s.cfg.peer || s.cfg.peer.pending, "A computer is already paired.");
      s.invitation = p.kind;
      return { link: s.cfg.address + "/#" + CODE, expires_in: s.expiresIn ?? 300, kind: p.kind };
    }
    if (action === "join") {
      require_(p.confirm === true && typeof p.link === "string" && p.link.includes("/#") && !s.cfg.peer);
      const [address, code] = p.link.split("/#");
      require_(address === OTHER && address !== s.cfg.address, "Choose a different device on this private network.", "invalid_address");
      require_(/^[A-Za-z0-9_-]{43}$/.test(code));
      if (s.expired) fail("This connection needs a valid invitation or device key.", "not_paired");
      s.cfg.peer = { address, id: PEER };
      return status();
    }
    if (action === "sync") { s.starting = true; s.refreshing = 2; return { requested: true }; }
    if (action === "media") {
      const d = docs[p.item_id];
      require_(d && !d.hidden, "That save is unavailable.", "item_missing");
      const file = d.media.find(m => m.key === p.key && m.device === p.device);
      require_(file, "Open media on its source computer.", "media_unavailable");
      if (file.device !== HERE && s.offlinePeer) fail("Cannot reach the other computer.", "peer_offline");
      require_(Number.isInteger(p.offset) && p.offset >= 0 && p.offset < file.size);
      const n = Math.min(262144, file.size - p.offset);
      const data = Buffer.alloc(n, p.offset / 262144 + 1).toString("base64");
      return { key: file.key, size: file.size, mime: file.mime, label: file.label, offset: p.offset, data };
    }
    fail("Invalid connected library request.");
  }
  s.handle = (body) => {
    s.calls.push(body);
    try {
      assert.equal(JSON.stringify(Object.keys(body).sort()), JSON.stringify(["action", "group", "params"]));
      assert.equal(body.group, "connected");
      return [200, { ...manage(body.action, body.params), ok: true }];
    } catch (e) {
      if (e instanceof assert.AssertionError) throw e;
      return [e.code === "busy" ? 409 : 400, { ok: false, code: e.code || "invalid_request", error: e.message }];
    }
  };
  s.docs = docs;
  return s;
}

const browser = await playwright.chromium.launch({ headless: true, args: ["--disable-gpu"] });
const failures = [];
const runs = [];
try {
  const matrix = base ? [["light", 1280]] : [["light", 1280], ["dark", 1280], ["dark", 320], ["light", 320]];
  for (const [theme, width] of matrix) {
    const be = backend();
    const errors = [];
    const logs = [];
    const remote = [];
    const context = await browser.newContext({ viewport: { width, height: width === 320 ? 640 : 900 }, colorScheme: theme,
      reducedMotion: "reduce", offline: true, serviceWorkers: "block", permissions: ["clipboard-read", "clipboard-write"] });
    await context.route("**/*", async (route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== ORIGIN) { remote.push(url.href); return route.abort(); }
      if (req.url().includes(CODE) || req.url().includes(JOIN_CODE)) errors.push("invitation in a request URL");
      if (url.pathname === "/dashboard") return route.fulfill({ contentType: "text/html", body: html });
      const asset = /^\/dashboard\/(qrcode\.js|workbench\.(css|js)|evidence\.js|channel-history\.js|connected-library\.js)$/.exec(url.pathname);
      if (asset) {
        const file = resolve(root, "assets/dashboard", basename(url.pathname));
        if ((base && asset[1] === "connected-library.js") || !existsSync(file)) return route.fulfill({ status: 404, body: "" });
        return route.fulfill({ contentType: url.pathname.endsWith(".css") ? "text/css" : "application/javascript", body: readFileSync(file) });
      }
      if (url.pathname.startsWith("/brand/fonts/")) {
        const font = resolve(root, "assets/brand/fonts", basename(url.pathname));
        return existsSync(font) ? route.fulfill({ contentType: "font/woff", body: readFileSync(font) }) : route.fulfill({ status: 404, body: "" });
      }
      if (url.pathname === "/workbench") {
        assert.equal(req.method(), "POST");
        assert.equal(req.headers()["x-uoink-token"], "fixture");
        const body = req.postDataJSON();
        if (body.action === "media" && be.mediaDelay) await new Promise(r => setTimeout(r, be.mediaDelay));
        const [status, reply] = be.handle(body);
        // A stopped media request is already gone. Fulfilling it may fail.
        return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(reply) }).catch(() => {});
      }
      return route.fulfill({ contentType: "application/json", body: JSON.stringify({ ok: true, token: "fixture", jobs: [], pending: [] }) });
    });
    const page = await context.newPage();
    page.setDefaultTimeout(6000);
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (msg) => logs.push(msg.text()));
    const tag = theme + "-" + width;
    const shot = async (name) => {
      const fits = await page.evaluate(() => {
        const content = document.getElementById("studyContent");
        return document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1
          && (!content || content.scrollWidth <= content.clientWidth + 1);
      });
      if (!fits) failures.push(`${tag} ${name}: horizontal overflow`);
      await page.screenshot({ path: join(out, `connected-${tag}-${name}.png`) });
    };
    await page.goto(ORIGIN + "/dashboard#settings/library");
    await page.evaluate(() => {
      loadLibraryActivity = startLibraryActivityTimer = stopLibraryActivityTimer = () => {};
      hydrateMarks(); wireEvents(); wireRoutes(); applyHashRoute();
    });
    const dialog = page.locator("#study");
    const statusHas = (text) => page.waitForFunction((t) => document.getElementById("studyStatus").textContent.includes(t), text);
    const manage = page.getByRole("button", { name: "Manage devices", exact: true });
    await manage.waitFor();
    if (base) {
      await manage.click();
      await page.locator("#toast").getByText("Reopen Uoink to load this tool.").waitFor();
      assert.equal(await dialog.evaluate(d => d.open), false, "no Manage devices tool on this revision");
      await page.evaluate(() => navigateTo("#library"));
      await page.getByRole("button", { name: "Connected library", exact: true }).click();
      assert.equal(await dialog.evaluate(d => d.open), false, "no Connected library tool on this revision");
      console.log("BASE: Settings > Manage devices and Library > Connected library show 'Reopen Uoink to load this tool.'");
      await context.close();
      continue;
    }
    const click = (name) => dialog.getByRole("button", { name, exact: true }).click();
    // The Windows clipboard stores CRLF line endings.
    const clip = async () => (await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n");

    // 1. Off by default. Explicit confirmation and the exact Serve command.
    await manage.click();
    await page.locator("#studyTitle").getByText("Manage devices").waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.id), "studyTitle");
    await dialog.getByText("Sharing is off").waitFor();
    const command = dialog.locator("code", { hasText: "tailscale serve" });
    assert.equal(await command.textContent(), "tailscale serve --bg --https=8443 http://127.0.0.1:5386");
    await dialog.getByText("Uoink never changes your Tailscale settings", { exact: false }).waitFor();
    const checkCertificateNotice = async () => {
      const notice = dialog.getByText("public certificate log", { exact: false });
      assert.ok(await notice.isVisible(), "Show the HTTPS name disclosure before sharing");
      assert.ok(await notice.evaluate(el => !!(el.compareDocumentPosition(el.closest("dialog").querySelector("code"))
        & Node.DOCUMENT_POSITION_FOLLOWING)), "Explain the public name before the Serve command");
    };
    await checkCertificateNotice();
    assert.equal(be.calls.filter(c => c.action !== "status").length, 0, "opening the tool changes nothing");
    await shot("setup");
    const addressBox = dialog.getByLabel("This computer’s private address");
    await addressBox.fill("https://desk.example.com");
    await click("Turn on sharing");
    await statusHas("Use your private https://computer.network.ts.net:8443 address.");
    assert.equal(be.calls.filter(c => c.action === "enable").length, 0, "invalid address is not sent");
    await addressBox.fill(ADDRESS);
    await click("Turn on sharing");
    await statusHas("Confirm");
    assert.equal(be.calls.filter(c => c.action === "enable").length, 0, "unconfirmed enable is not sent");
    await dialog.getByLabel("I set up Tailscale Serve", { exact: false }).check();
    await addressBox.press("Enter");
    await dialog.getByText("Sharing is on").waitFor();
    assert.deepEqual(be.calls.find(c => c.action === "enable").params, { address: ADDRESS, confirm: true });
    await dialog.getByText(ADDRESS).first().waitFor();
    const setup = dialog.locator("summary", { hasText: "Tailscale Serve setup" });
    await setup.click();
    await checkCertificateNotice();
    await setup.click();

    // 2. Phone: single-use link with a QR code that is never logged or put in a URL.
    await click("Pair a phone");
    const qr = dialog.locator("svg[role=img]");
    await qr.waitFor();
    assert.ok((await qr.locator("path").getAttribute("d")).length > 200, "QR code drawn from the link");
    const phoneLink = dialog.getByLabel("Phone link");
    assert.equal(await phoneLink.inputValue(), ADDRESS + "/#" + CODE);
    await dialog.getByText("Read only", { exact: false }).first().waitFor();
    await dialog.getByText(/Expires in [45]:\d\d/).waitFor();
    await shot("phone-invite");
    const qrBox = await qr.boundingBox();
    const panelBox = await dialog.locator("#studyContent").boundingBox();
    assert.ok(qrBox.y >= panelBox.y-1 && qrBox.y+qrBox.height <= panelBox.y+panelBox.height+1,
      "entire pairing code should appear after the user asks for it "+JSON.stringify({qrBox,panelBox}));
    await click("Copy phone link");
    assert.equal(await clip(), ADDRESS + "/#" + CODE);
    await click("Done");
    assert.equal(await dialog.locator("svg[role=img]").count(), 0, "invitation removed when done");
    assert.ok(!(await page.url()).includes(CODE));
    // Short-lived: an expired invitation disappears from the screen.
    be.expiresIn = 1;
    await click("Pair a phone");
    await dialog.getByText("This invitation expired", { exact: false }).waitFor({ timeout: 4000 });
    assert.equal(await dialog.getByLabel("Phone link").count(), 0);
    be.expiresIn = undefined;
    be.cfg.phone = "f".repeat(64); // The phone claimed a fresh invitation.
    await click("Check status");
    await dialog.getByText("Phone paired · read only").waitFor();

    // 3. Computer: copy an invitation here, or paste one from the other computer.
    await click("Invite a computer");
    assert.equal(await dialog.getByLabel("Computer link").inputValue(), ADDRESS + "/#" + CODE);
    await click("Done");
    be.cfg.peer = { address: OTHER, id: PEER, pending: true };
    be.last = { online: false, reason: "not_paired" };
    await click("Check status");
    await dialog.getByText("Waiting for confirmation", { exact: true }).waitFor();
    if (tag === "light-1280") assert.doesNotMatch(await dialog.innerText(), /paired anymore/);
    await click("Invite a computer");
    assert.equal(await dialog.getByLabel("Computer link").inputValue(), ADDRESS + "/#" + CODE);
    await click("Done");
    delete be.cfg.peer;
    be.last = {};
    await click("Check status");
    const joinBox = dialog.getByLabel("Link from the other computer");
    await joinBox.fill(OTHER + "/#" + JOIN_CODE);
    await click("Join");
    await statusHas("Confirm");
    await dialog.getByLabel("Share my saved words with this computer", { exact: false }).check();
    if (tag === "dark-1280") {
      be.expired = true;
      await click("Join");
      await statusHas("new invitation");
      be.expired = false;
      await joinBox.fill(OTHER + "/#" + JOIN_CODE);
    }
    await click("Join");
    await dialog.getByText("Computer paired").waitFor();
    assert.equal(await dialog.getByLabel("Link from the other computer").count(), 0, "one computer at a time");
    assert.equal(await dialog.getByRole("button", { name: "Invite a computer" }).count(), 0);

    // 4. Update, busy and retry.
    await click("Update now");
    await dialog.getByText("Last update", { exact: false }).waitFor();
    await dialog.getByText("5 changes from the other computer", { exact: false }).waitFor({ timeout: 8000 });
    await dialog.getByText("1 save skipped", { exact: false }).waitFor();
    be.warning = "The private reader port is busy. Your pairing is safe. Retry after the port is free.";
    be.port = null; // The service reports this warning only when it could not listen.
    await click("Check status");
    await dialog.getByText("port is busy", { exact: false }).waitFor();
    await click("Try again");
    await dialog.getByText("port is busy", { exact: false }).waitFor({ state: "detached" });
    await shot("paired");

    // 5. Pause and resume keep the pairing.
    await click("Pause sharing");
    await dialog.getByText("Sharing is paused").waitFor();
    assert.equal(be.cfg.peer.id, PEER);
    // A lost phone can be removed without turning sharing back on.
    assert.equal(await dialog.getByRole("button", { name: "Pair a new phone" }).count(), 0);
    await click("Remove phone");
    await click("Remove phone access");
    await dialog.getByText("Phone removed.").waitFor();
    assert.equal(await dialog.getByRole("button", { name: "Remove phone" }).count(), 0);
    assert.equal(be.cfg.phone, null);
    assert.equal(be.cfg.paused, true);
    be.cfg.phone = "f".repeat(64);
    await page.locator("#studyClose").click();
    await page.evaluate(() => navigateTo("#library"));
    await page.getByRole("button", { name: "Connected library", exact: true }).click();
    await dialog.getByRole("button", { name: "Read On the water" }).click();
    await dialog.getByText("Morning on the bay.").waitFor();
    assert.equal(await dialog.getByRole("button", {name:/^Load /}).count(), 0);
    await dialog.getByText("Resume sharing to load media.", {exact:false}).first().waitFor();
    await page.locator("#studyClose").click();
    await page.evaluate(() => navigateTo("#settings/library"));
    await manage.click();
    await click("Resume sharing");
    await dialog.getByText("Sharing is on").waitFor();

    // 6. Revoke the phone needs a second step and is honest about offline copies.
    await click("Remove phone");
    await dialog.getByText("Text the phone already kept offline stays", { exact: false }).waitFor();
    await click("Keep phone");
    assert.equal(be.cfg.phone, "f".repeat(64));
    await click("Remove phone");
    await click("Remove phone access");
    await dialog.getByText("No phone paired").waitFor();
    assert.equal(be.cfg.phone, null);

    // 7. Library > Connected library: search by words, paging, link duplicate check.
    await page.locator("#studyClose").click();
    await page.evaluate(() => navigateTo("#library"));
    await page.getByRole("button", { name: "Connected library", exact: true }).click();
    await page.locator("#studyTitle").getByText("Connected library").waitFor();
    await dialog.getByText("32 saves").waitFor();
    assert.equal(await dialog.getByRole("button", { name: /^Read / }).count(), 25);
    await click("Next");
    await dialog.getByText("26–32 of 32").waitFor();
    assert.equal(be.calls.filter(c => c.action === "search").at(-1).params.offset, 25);
    await click("Previous");
    await dialog.getByText("1–25 of 32").waitFor();
    be.busyOnce.add("search");
    const wordsBox = dialog.getByLabel("Words");
    await wordsBox.fill("lighthouse");
    await wordsBox.press("Enter");
    await dialog.getByText("Uoink is busy", { exact: false }).first().waitFor();
    await click("Try again");
    await dialog.getByText("1 save").first().waitFor();
    await dialog.getByText("The river passed the old lighthouse.").first().waitFor();
    await dialog.getByText("0:34").first().waitFor();
    await wordsBox.fill("");
    await dialog.getByLabel("Link", { exact: true }).fill("https://youtube.com/watch?v=" + VIDEO);
    await click("Search");
    await dialog.getByText("Already saved", { exact: false }).waitFor();
    await dialog.getByLabel("Link", { exact: true }).fill("https://example.org/new-page");
    await click("Search");
    await dialog.getByText("Not saved on either computer", { exact: false }).waitFor();
    await dialog.getByLabel("Link", { exact: true }).fill("");
    await wordsBox.fill("harbor notes");
    await click("Search");
    // Untrusted titles and text render as text.
    await dialog.getByText(HOSTILE, { exact: true }).first().waitFor();
    assert.equal(await page.evaluate(() => window.__owned), undefined);
    assert.equal(await dialog.locator("img[src=x], b, script").count(), 0);
    await dialog.getByText("Other computer").first().waitFor();
    await shot("search");

    // 8. Read, copy timed text and comments, pin, shelves, notes.
    await wordsBox.fill("");
    await click("Search");
    await dialog.getByRole("button", { name: "Read On the water" }).click();
    await dialog.getByRole("heading", { name: "On the water" }).waitFor();
    assert.equal(await dialog.locator("#studyTitle").innerText(), "On the water");
    assert.equal(await dialog.locator("#studyContext").textContent(), "Connected library");
    await dialog.getByText("Morning on the bay.").waitFor();
    await click("Copy timed text");
    const timed = await clip();
    assert.ok(timed.startsWith("0:03 Morning on the bay.\n0:34 The river passed the old lighthouse."), timed.slice(0, 120));
    assert.ok(timed.includes("On the water · https://www.youtube.com/watch?v=" + VIDEO));
    await dialog.getByRole("button", { name: "Copy line at 0:34" }).click();
    const line = await clip();
    assert.ok(line.startsWith("The river passed the old lighthouse.") && line.includes("t=34s"), line);
    await click("Copy comments");
    const comments = await clip();
    assert.equal(comments, "How long is this river?\n  ↳ About 40 miles.");
    await dialog.getByRole("button", { name: "Pin 0:03" }).click();
    await dialog.getByRole("button", { name: "Remove pin at 0:03" }).waitFor();
    assert.deepEqual(be.calls.filter(c => c.action === "edit").at(-1).params, { item_id: VIDEO, operation: "pin", value: 3 });
    await dialog.getByRole("button", { name: "Remove pin at 0:03" }).click();
    await dialog.getByRole("button", { name: "Pin 0:03" }).waitFor();
    const shelfBox = dialog.getByLabel("Add to a shelf");
    await shelfBox.fill("Rivers");
    await shelfBox.press("Enter");
    await dialog.getByRole("button", { name: "Remove from Rivers" }).waitFor();
    await dialog.getByRole("button", { name: "Remove from Water" }).click();
    await dialog.getByRole("button", { name: "Remove from Water" }).waitFor({ state: "detached" });
    assert.deepEqual(be.docs[VIDEO].shelves, ["Rivers"]);
    const note = dialog.getByLabel("New note");
    await note.fill("Use the <i>lighthouse</i> line.");
    await click("Add note");
    await dialog.getByText("Use the <i>lighthouse</i> line.", { exact: true }).waitFor();
    await click("Edit note");
    await dialog.getByLabel("Edit note text").fill("Use the lighthouse line first.");
    await click("Save note");
    await dialog.getByText("Use the lighthouse line first.", { exact: true }).waitFor();
    await click("Remove note");
    await click("Remove this note");
    await dialog.getByText("Use the lighthouse line first.", { exact: true }).waitFor({ state: "detached" });
    assert.equal(be.docs[VIDEO].notes.length, 0);
    await shot("reader");

    // 9. Media only on request, bounded chunks, cancel, size limit.
    const mediaCalls = () => be.calls.filter(c => c.action === "media").length;
    assert.equal(mediaCalls(), 0, "reading never downloads media");
    await dialog.getByText("Video · 900 MB", { exact: false }).waitFor();
    await dialog.getByText("too large to open here", { exact: false }).waitFor();
    be.mediaDelay = 400;
    await dialog.getByRole("button", { name: "Load thumbnail · 0.3 MB" }).click();
    await dialog.getByText(/Loading thumbnail/).waitFor();
    await dialog.getByRole("button", { name: "Stop loading" }).click();
    await dialog.getByRole("button", { name: "Load thumbnail · 0.3 MB" }).waitFor();
    await page.waitForTimeout(900);
    assert.equal(mediaCalls(), 1, "Stop prevents further chunk requests");
    be.mediaDelay = 0;
    await dialog.getByRole("button", { name: "Load thumbnail · 0.3 MB" }).click();
    await dialog.locator("img[alt='Thumbnail']").waitFor();
    const reqs = be.calls.filter(c => c.action === "media").slice(1);
    assert.deepEqual(reqs.map(c => c.params.offset), [0, 262144]);
    assert.deepEqual(reqs[0].params, { item_id: VIDEO, device: HERE, key: "1".repeat(32), offset: 0 });
    assert.ok((await dialog.locator("img[alt='Thumbnail']").getAttribute("src")).startsWith("blob:"));

    // 10. Hide and restore.
    await click("Hide from connected library");
    await dialog.getByText("Hidden from connected search", { exact: false }).waitFor();
    await statusHas("offline");
    await dialog.getByLabel("Show hidden saves").check();
    await click("Search");
    await dialog.getByRole("button", { name: "Restore On the water" }).click();
    await dialog.getByText("Restored", { exact: false }).waitFor();
    assert.equal(be.docs[VIDEO].hidden, false);

    // 11. Media from an asleep computer: clear message and retry.
    await dialog.getByLabel("Show hidden saves").uncheck();
    await wordsBox.fill("chart");
    await click("Search");
    await dialog.getByRole("button", { name: "Read " + HOSTILE }).click();
    await dialog.getByText("The <script>alert(1)</script> stays text.").waitFor();
    await dialog.getByText("Saved on the other computer", { exact: false }).first().waitFor();
    be.offlinePeer = true;
    await dialog.getByRole("button", { name: "Load audio · 0.6 MB" }).click();
    await dialog.getByText("asleep or offline", { exact: false }).first().waitFor();
    be.offlinePeer = false;
    await dialog.getByRole("button", { name: "Try audio again" }).click();
    await dialog.locator("audio").waitFor();
    await click("Back to results");
    await dialog.getByRole("button", { name: "Read " + HOSTILE }).waitFor();
    assert.equal(await page.evaluate(() => document.activeElement?.textContent), "Read");

    // 12. Disconnect: two steps, honest archive.
    await page.locator("#studyClose").click();
    await page.evaluate(() => navigateTo("#settings/library"));
    await manage.click();
    await dialog.getByText("Sharing is on").waitFor();
    await click("Disconnect");
    await dialog.getByText("Your own saves stay where they are", { exact: false }).waitFor();
    await dialog.getByText("can’t import it back", { exact: false }).waitFor();
    await shot("disconnect");
    if (width === 320) {
      be.disconnectFailure = theme === "light" ? "archive" : "identity";
      await click("Disconnect and remove copies");
      await dialog.getByText("Sharing is paused", {exact: true}).waitFor();
      assert.equal(await dialog.getByRole("button", { name: /Update now|Keep sharing|Pause sharing|Pair a phone/ }).count(), 0);
      if (theme === "light") {
        await dialog.getByText("edit archive", {exact: false}).first().waitFor();
        await click("Resume sharing");
        await dialog.getByText("Sharing is on", {exact: true}).waitFor();
      } else {
        await dialog.getByText("Disconnecting was interrupted", {exact: false}).first().waitFor();
        assert.equal(await dialog.getByRole("button", { name: "Resume sharing" }).count(), 0);
      }
      await click("Disconnect");
    }
    await click("Disconnect and remove copies");
    await dialog.getByText("my-edits-" + HERE + ".jsonl", { exact: false }).waitFor();
    await dialog.getByText("Sharing is off").waitFor();
    assert.equal(be.calls.find(c => c.action === "disable").params.confirm, true);

    // Reopening a stale catalog takes a second explicit confirmation, tied to this address.
    be.stale = true;
    await addressBox.fill(ADDRESS);
    await dialog.getByLabel("I set up Tailscale Serve", { exact: false }).check();
    await click("Turn on sharing");
    await dialog.getByText("Keep existing copies", { exact: true }).waitFor();
    assert.equal(be.calls.filter(c => c.params.clear).length, 0);
    await click("Keep existing copies");
    assert.ok(be.stale && !be.port);
    assert.equal(await dialog.getByRole("button", {name:"Check status"}).count(), 1);
    await click("Turn on sharing");
    await click("Archive edits and start sharing");
    await dialog.getByText("my-edits-recovered-01234567.jsonl", { exact: false }).waitFor();
    assert.deepEqual(be.calls.filter(c => c.params.clear).map(c => c.params),
      [{ address: ADDRESS, confirm: true, clear: true }]);

    // If clearing committed but forgetting the old key failed, never offer resume.
    be.cfg.paused = true; be.cfg.disconnecting = true; be.port = null;
    be.warningCode = "disconnect_pending";
    be.warning = "Disconnecting was interrupted. Choose Disconnect again to finish.";
    await click("Check status");
    await dialog.getByText("Disconnecting was interrupted", { exact: false }).first().waitFor();
    assert.equal(await dialog.getByRole("button", { name: /Resume|Try again|Pause/ }).count(), 0);
    await click("Disconnect");
    await click("Disconnect and remove copies");
    await dialog.getByText("Sharing is off").waitFor();

    // A read error must not be mistaken for a first-time pairing.
    be.warning = "Could not read the private pairing settings in connected/device.json.";
    be.warningCode = "pairing_unreadable";
    await page.locator("#studyClose").click();
    await manage.click();
    await dialog.getByText("connected/device.json", { exact: false }).first().waitFor();
    assert.equal(await dialog.getByRole("button", { name: "Turn on sharing" }).count(), 0);
    await click("Resume sharing");
    await dialog.getByText("Sharing is on").waitFor();
    await click("Disconnect");
    await click("Disconnect and remove copies");
    await dialog.getByText("Sharing is off").waitFor();

    // 13. Library tool when sharing is off points to setup without errors.
    await page.locator("#studyClose").click();
    await page.evaluate(() => navigateTo("#library"));
    await page.getByRole("button", { name: "Connected library", exact: true }).click();
    await dialog.getByText("Turn on sharing in Settings", { exact: false }).waitFor();
    await click("Set up devices");
    await page.locator("#studyTitle").getByText("Manage devices").waitFor();

    for (const text of logs) if (text.includes(CODE) || text.includes(JOIN_CODE)) errors.push("invitation in console");
    assert.deepEqual(remote, [], "no network outside the fixture origin");
    assert.deepEqual(errors, []);
    runs.push(tag);
    await context.close();
  }
} finally {
  await browser.close();
}

// Reply shapes from the real service (tests/test_connected_desktop.py) must
// match the fake, so the browser run cannot pass against an invented contract.
if (!base && input.contract) {
  // Only the simulated laptop can answer a join in this two-device fixture.
  const pair = backend();
  const request = (action, params) => pair.handle({ group: "connected", action, params })[1];
  assert.equal(request("enable", { address: ADDRESS, confirm: true }).ok, true);
  const join = address => request("join", { link: address + "/#" + JOIN_CODE, confirm: true });
  assert.equal(join(ADDRESS).code, "invalid_address");
  assert.equal(join("https://unrelated.tail1234.ts.net:8443").code, "invalid_address");
  assert.equal(join(OTHER).computer, OTHER);

  const be = backend();
  const keys = (body) => Object.keys(be.handle({ group: "connected", action: body[0], params: body[1] })[1]).filter(k => k !== "ok").sort();
  const shapes = {
    off: keys(["status", {}]),
    enable: keys(["enable", { address: ADDRESS, confirm: true }]),
    status: keys(["status", {}]),
    invite: keys(["invite", { kind: "phone" }]),
    search: keys(["search", {}]),
    summary: Object.keys(be.handle({ group: "connected", action: "search", params: {} })[1].items[0]).sort(),
    read: keys(["read", { item_id: VIDEO }]),
    media: keys(["media", { item_id: VIDEO, device: HERE, key: "1".repeat(32), offset: 0 }]),
    edit: keys(["edit", { item_id: VIDEO, operation: "pin", value: 3 }]),
    disable: keys(["disable", { confirm: true }]),
  };
  for (const [name, expected] of Object.entries(input.contract)) {
    try { assert.deepEqual(shapes[name], [...expected].sort()); }
    catch { failures.push(`contract ${name}: fake ${JSON.stringify(shapes[name])} real ${JSON.stringify([...expected].sort())}`); }
  }
  console.log("contract: compared " + Object.keys(input.contract).join(", "));
}
// Documents made by the real Catalog render, copy and load media correctly.
if (!base && input.documents) {
  const docs = Object.fromEntries(Object.entries(input.documents).map(([id, doc]) => [id, { ...doc, item_id: id }]));
  const be = backend(docs);
  Object.assign(be, { exists: true, cfg: { device: HERE, address: ADDRESS }, port: 5386 });
  const browser2 = await playwright.chromium.launch({ headless: true, args: ["--disable-gpu"] });
  try {
    const context = await browser2.newContext({ viewport: { width: 1280, height: 900 }, offline: true, serviceWorkers: "block",
      permissions: ["clipboard-read", "clipboard-write"] });
    await context.route("**/*", async (route) => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== ORIGIN) return route.abort();
      if (url.pathname === "/dashboard") return route.fulfill({ contentType: "text/html", body: html });
      const file = resolve(root, "assets/dashboard", basename(url.pathname));
      if (url.pathname.startsWith("/dashboard/")) return existsSync(file)
        ? route.fulfill({ contentType: url.pathname.endsWith(".css") ? "text/css" : "application/javascript", body: readFileSync(file) })
        : route.fulfill({ status: 404, body: "" });
      if (url.pathname === "/workbench") {
        const [status, reply] = be.handle(req.postDataJSON());
        return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(reply) }).catch(() => {});
      }
      return route.fulfill({ contentType: "application/json", body: JSON.stringify({ ok: true, token: "fixture", jobs: [], pending: [] }) });
    });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.setDefaultTimeout(6000);
    await page.goto(ORIGIN + "/dashboard#library");
    await page.evaluate(() => { loadLibraryActivity = startLibraryActivityTimer = stopLibraryActivityTimer = () => {};
      hydrateMarks(); wireEvents(); wireRoutes(); applyHashRoute(); });
    const dialog = page.locator("#study");
    const m = (s) => Math.floor(s / 60) + ":" + String(Math.floor(s) % 60).padStart(2, "0");
    for (const doc of Object.values(docs)) {
      await page.getByRole("button", { name: "Connected library", exact: true }).click();
      await dialog.getByRole("button", { name: "Read " + doc.title, exact: true }).click();
      await dialog.getByRole("heading", { name: doc.title, exact: true }).waitFor();
      for (const cue of doc.cues.slice(0, 50)) await dialog.getByText(cue.text, { exact: true }).first().waitFor();
      if (doc.cues.length) {
        await dialog.getByRole("button", { name: "Copy timed text", exact: true }).click();
        const copied = (await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n");
        assert.equal(copied, doc.cues.map(c => m(c.start) + " " + c.text).join("\n") + "\n\n" + [doc.title, doc.url].filter(Boolean).join(" · "));
      }
      for (const comment of doc.comments) await dialog.getByText(comment.text, { exact: false }).first().waitFor();
      for (const note of doc.notes) await dialog.getByText(note.text, { exact: true }).waitFor();
      assert.equal(await dialog.locator("b, script, img[src=x]").count(), 0, "saved text never becomes markup");
      for (const pin of doc.pins) await dialog.getByRole("button", { name: "Remove " + m(pin.seconds) + " from pins" }).waitFor();
      const file = doc.media.find(f => f.size <= 200 * 1024 * 1024);
      if (file) {
        await dialog.getByRole("button", { name: new RegExp("^Load " + file.label.toLowerCase()) }).click();
        await dialog.locator(file.mime.startsWith("image/") ? "img" : file.mime.startsWith("audio/") ? "audio" : "video").first().waitFor();
      }
      await page.locator("#studyClose").click();
    }
    assert.deepEqual(errors, []);
    runs.push("real-catalog");
    console.log("real-catalog: " + Object.keys(docs).length + " document(s) rendered, copied and loaded");
  } finally {
    await browser2.close();
  }
}
if (failures.length) {
  console.error(failures.join("\n"));
  process.exit(1);
}
console.log("PASS connected desktop browser: " + (base ? "base revision has no route" : runs.join(", ")));
