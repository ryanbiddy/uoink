// Offline Library search and timestamp navigation in the shipped dashboard.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { existsSync, readFileSync, mkdirSync } from "node:fs";
import { resolve, basename } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
let playwright;
try {
  playwright = require(process.env.UOINK_PLAYWRIGHT_PATH || "playwright");
} catch (error) {
  if (error.code !== "MODULE_NOT_FOUND") throw error;
  console.log("SKIP Library search browser: Playwright is not installed.");
  process.exit(77);
}
if (!existsSync(playwright.chromium.executablePath())) {
  console.log("SKIP Library search browser: Chromium is not installed.");
  process.exit(77);
}
const root = fileURLToPath(new URL("../../", import.meta.url));
const out = resolve(root, "_scratch/library-search-qa");
mkdirSync(out, { recursive: true });
const source = readFileSync(resolve(root, "assets/dashboard/index.html"), "utf8");
const html = source.slice(0, source.indexOf("    init().catch(")) + "</script></body></html>";
const quote = "A pressurized rover keeps the crew and their equipment safe on the Moon.";
const rows = [
  { video_id: "moon", title: "Moon Base episode", source_type: "episode", platform: "podcast", timestamp_seconds: 92.5 },
  { video_id: "rovers", title: "Rovers video", source_type: "video", platform: "youtube", timestamp_seconds: 214 },
  { video_id: "defenders", title: "Planetary Defenders", source_type: "video", platform: "youtube", timestamp_seconds: 18 },
].map((row, i) => ({ ...row, timestamp_seconds: i === 0 ? 0 : row.timestamp_seconds,
  author: "Space Research", yoinked_at: `2026-11-0${i + 1}T12:00:00Z`,
  passage_verified: true, passage: { text: i === 2 ? "A rover detects an asteroid." : quote, start: row.timestamp_seconds },
  source_url: `https://www.youtube.com/watch?v=${row.video_id}`, has_transcript: true, transcript_source: "captions" }));
const browser = await playwright.chromium.launch({ headless: true });
const errors = [];
const remote = [];
let combinations = 0;
try {
  for (const theme of ["light", "dark"]) for (const width of [1440, 390]) {
    const searches = [];
    let detailReads = 0;
    let savedDraft = null;
    const context = await browser.newContext({ viewport: { width, height: 900 }, colorScheme: theme,
      reducedMotion: "reduce", offline: true, serviceWorkers: "block" });
    await context.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.hostname !== "uoink.test" || url.port) {
        remote.push(url.href);
        return route.abort();
      }
      if (url.pathname === "/dashboard") return route.fulfill({ contentType: "text/html", body: html });
      if (url.pathname === "/dashboard/qrcode.js") return route.fulfill({
        contentType: "application/javascript", body: readFileSync(resolve(root, "assets/dashboard/qrcode.js")),
      });
      if (url.pathname.startsWith("/brand/fonts/")) return route.fulfill({ contentType: "font/woff", body: readFileSync(resolve(root, "assets/brand/fonts", basename(url.pathname))) });
      let body = { ok: true, token: "fixture", jobs: [], pending: [] };
      if (url.pathname === "/writing/style-anchors") {
        body.anchors = [{ id: 5, name: "Troubleshooting software", is_default: true, active: false }];
      }
      if (url.pathname === "/memory/search") {
        const params = Object.fromEntries(url.searchParams);
        searches.push(params);
        let results = params.q && params.match === "strict" ? rows.slice(0, 2) : rows.slice();
        if (params.sort === "newest") results.reverse();
        if (params.sort === "title") results.sort((a, b) => a.title.localeCompare(b.title));
        body = { ok: true, results, total: results.length, corpus_total: 3, state: "matches", search_mode: "keyword" };
      }
      if (url.pathname === "/writing/draft" && route.request().method() === "POST") {
        const req = route.request().postDataJSON();
        savedDraft = { id: 19, kind: req.kind, yoink_id: req.source_yoink_id, body: req.body };
        body = { ok: true, id: 19, draft: savedDraft };
      }
      if (url.pathname === "/writing/draft/19" && savedDraft) {
        body = { ok: true, draft: savedDraft, body: savedDraft.body };
      }
      if (url.pathname === "/api/corpus/v1/items/moon") {
        body = { ok: true, data: { item: rows[0], attachments: [] } };
      }
      if (url.pathname.endsWith("/details")) {
        detailReads++;
        body = { ok: true, title: "Moon Base episode", transcript: [
          ...Array.from({ length: 8 }, (_, i) => ({ start: i * 10, end: i * 10 + 4,
            text: "An introduction to the lunar mission and the crew's daily work. ".repeat(4) })),
          { start: 92.5, end: 105, text: quote },
          { start: 108, end: 108.8, text: "Where does the crew sleep?", speaker: "Alex" },
          { start: 109, end: 110, text: "Inside the rover.", speaker: "Alex",
            deep_link: "https://example.org/episode?t=109" },
          ...Array.from({ length: 8 }, (_, i) => ({ start: 110 + i * 10, end: 114 + i * 10,
            text: "The team continues the mission and checks the equipment. ".repeat(4) })),
        ] };
      }
      return route.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
    });
    const page = await context.newPage();
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto("http://uoink.test/dashboard#library");
    const prepare = () => page.evaluate(() => {
      loadLibraryActivity = startLibraryActivityTimer = stopLibraryActivityTimer = () => {};
      hydrateMarks();
      wireEvents();
      wireRoutes();
      applyHashRoute();
    });
    await prepare();
    await page.evaluate(() => loadLibrary({ reset: true, jobs: false }));
    assert.equal(searches.at(-1).sort, "newest");
    await page.locator("#searchInput").fill("pressurized rover");
    await page.waitForFunction(() => document.querySelectorAll("#libraryGrid .card-match q").length === 2);
    assert.equal(searches.at(-1).match, "strict");
    assert.equal(searches.at(-1).sort, "relevance");
    assert.equal(searches.at(-1).mode, "keyword");
    assert.equal(await page.locator("#libraryGrid .card-match q").first().textContent(), quote);
    assert.equal(await page.locator('[data-card-id="defenders"]').count(), 0);
    if (width === 390) {
      assert.equal(await page.locator("#searchInput").evaluate(el => {
        const style = getComputedStyle(el);
        const bleed = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
        const bounds = el.getBoundingClientRect();
        for (let parent = el.parentElement; parent; parent = parent.parentElement) {
          if (!["clip", "hidden"].includes(getComputedStyle(parent).overflowX)) continue;
          const frame = parent.getBoundingClientRect();
          if (bounds.left - bleed < frame.left || bounds.right + bleed > frame.right) return false;
        }
        return el.matches(":focus-visible") && parseFloat(style.outlineWidth) >= 2;
      }), true, "the complete search focus ring fits inside each clipping ancestor");
    }
    assert.equal(await page.locator("#libraryInsights").isVisible(), false, "keep unrelated statistics out of search results");
    if (width === 390) {
      const button = page.locator("#libraryGrid .card-write").first();
      assert.equal(await button.evaluate(el => getComputedStyle(el).borderColor !== "rgba(0, 0, 0, 0)"), true,
        "a visible phone action should look like a button");
    }
    await page.screenshot({ path: resolve(out, `search-${theme}-${width}.png`) });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1), "search fits the viewport");
    const link = page.getByRole("link", { name: "Open Moon Base episode at 1:32" });
    if (width === 1440) {
      await link.focus();
      await page.keyboard.press("Enter");
    } else {
      await link.click();
    }
    await page.waitForFunction(() => document.activeElement.dataset.readerSeconds === "92.5");
    assert.equal(new URL(page.url()).hash, "#item/moon?t=92.5");
    assert.equal(detailReads, 1, "timestamp link opens once, without the row's generic click winning");
    const paragraph = page.locator('.reader-para[data-reader-seconds="92.5"]');
    assert.equal(await paragraph.locator("p").textContent(), quote);
    const box = await paragraph.boundingBox();
    await page.screenshot({ path: resolve(out, `moment-${theme}-${width}.png`) });
    const crumbs = await page.locator("#tab-yoink > .reader-crumbs").boundingBox();
    assert.ok(box.y >= crumbs.y + crumbs.height && box.y < 900, `matched paragraph is visible below the sticky breadcrumb: ${JSON.stringify({ box, crumbs })}`);
    assert.ok(box.y - (crumbs.y + crumbs.height) <= 14,
      "a jumped-to passage starts below the breadcrumb without a clipped line in between");
    await page.evaluate(() => { location.hash = "#item/moon?t=0"; });
    await page.waitForFunction(() => document.activeElement.dataset.readerSeconds === "0");
    assert.equal(detailReads, 1, "changing the open item's timestamp reuses its transcript");
    await page.goBack();
    await page.waitForFunction(() => document.activeElement.dataset.readerSeconds === "92.5");
    assert.equal(detailReads, 1, "Back between moments reuses the open item");
    await page.goBack();
    await page.waitForFunction(() => state.activeTab === "library");
    await page.locator("#sortFilter").selectOption("oldest");
    await page.waitForFunction(() => !state.loading && state.filters.sort === "oldest" && !state.libraryResetPending);
    assert.equal(searches.at(-1).sort, "oldest");
    await page.locator("#matchFilter").selectOption("forgiving");
    await page.waitForFunction(() => document.querySelectorAll("#libraryGrid .uoink-card").length === 3);
    assert.equal(searches.at(-1).sort, "oldest");
    assert.equal(searches.at(-1).mode, "auto");
    await page.locator("#searchInput").fill("");
    await page.waitForFunction(() => !state.loading && !state.libraryResetPending && !state.filters.q);
    assert.equal(searches.at(-1).sort, "newest");
    assert.equal(await page.locator("#libraryGrid .card-match").count(), 0);
    assert.equal(await page.locator("#libraryInsights").isVisible(), true, "clearing search restores insights");
    await page.goto("http://uoink.test/dashboard#item/moon?t=92.5");
    await page.reload();
    await prepare();
    await page.waitForFunction(() => document.activeElement.dataset.readerSeconds === "92.5");
    assert.equal(await page.locator("#yoinkHeading").textContent(), "Moon Base episode");
    // Only the cue's own time should appear on the focused quote. The
    // earlier words still have their original time when we jump back.
    await page.evaluate(() => { location.hash = "#item/moon?t=109"; });
    const match = page.locator(".reader-para.is-current");
    await match.locator("mark", { hasText: "Inside the rover." }).waitFor();
    assert.deepEqual(await match.locator(".reader-time:visible").allInnerTexts(), ["1:49"]);
    assert.equal(await match.locator("a.reader-time").getAttribute("href"), "https://example.org/episode?t=109");
    assert.doesNotMatch(await match.innerText(), /Where does the crew sleep/);
    assert.equal(await match.locator(".reader-copy").evaluate(el =>
      getComputedStyle(el).borderColor !== "rgba(0, 0, 0, 0)"), true);
    await page.evaluate(() => { location.hash = "#item/moon?t=108"; });
    await match.locator("mark", { hasText: "Where does the crew sleep?" }).waitFor();
    assert.deepEqual(await match.locator(".reader-time:visible").allInnerTexts(), ["1:48"]);
    assert.equal(await match.locator("p").textContent(), "Alex Where does the crew sleep? Inside the rover.");
    assert.equal(await page.locator(".reader-para p").evaluateAll(pp =>
      pp.filter(p => p.textContent.includes("Where does the crew sleep?")).length), 1);
    // Continue from a saved item to a manual draft without a writing provider.
    await page.locator('[data-tab-button="writing"]').click();
    const intro = page.locator(".teach-card:has(#editWritingDraft)");
    const size = await intro.locator(".teach-kicker").evaluate(el => parseFloat(getComputedStyle(el).fontSize));
    const inset = await page.locator("#generateAdvanced .advanced-body").evaluate(el =>
      parseFloat(getComputedStyle(el).paddingTop));
    assert.ok(size >= 12 && inset >= 8, `Writing Studio at ${width}px: ${size}px label, ${inset}px above Angle`);
    if (width === 390) {
      await page.setViewportSize({ width: 320, height: 700 });
      await page.locator('[data-toggle-style-anchor="5"]').waitFor();
      const advanced = page.locator("#generateAdvanced > summary");
      const outside = () => page.locator("#tab-writing :is(input, textarea, select, button, summary, .advanced-hint, .teach-card)").evaluateAll(items =>
        items.filter(el => {
          const panel = el.closest(".anchor-row, .panel");
          if (!panel) return false;
          const rect = el.getBoundingClientRect();
          const pane = panel.getBoundingClientRect();
          return rect.width && rect.height && (rect.left < pane.left - 1 || rect.right > pane.right + 1);
        }).map(el => el.id || el.textContent.trim().slice(0, 30) || el.className));
      assert.deepEqual(await outside(), [], "Writing controls fit inside their cards when collapsed");
      await advanced.click();
      assert.deepEqual(await outside(), [], "Writing controls fit inside their cards when expanded");
      await advanced.click();
      const revise = page.locator("#writingPreviewPanel summary");
      const inside = el => {
        const pane = el.closest("#writingPreviewPanel").getBoundingClientRect();
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.left >= Math.max(0, pane.left) && rect.right <= Math.min(innerWidth, pane.right);
      };
      assert.ok(await revise.evaluate(inside), "Revise fits inside Preview on a narrow phone");
      await revise.click();
      assert.ok(await page.locator("#writingPreviewPanel .action-menu-popover").evaluate(inside),
        "the open Revise menu fits inside Preview");
      await revise.click();
      await page.setViewportSize({ width, height: 900 });
    }
    const start = page.locator("#editWritingDraft");
    await start.focus();
    await page.keyboard.press("Enter");
    const editor = page.locator("[data-thread-text]").first();
    assert.equal(await page.evaluate(() => document.activeElement?.dataset?.threadText ?? document.activeElement?.id), "0",
      `move keyboard focus to the editable draft in ${theme} at ${width}px`);
    const draft = "A <lunar> rover.\n\nThe crew sleeps inside.";
    await page.keyboard.insertText(draft);
    assert.equal(await editor.inputValue(), draft, "pasting over an empty draft cannot append placeholder text");
    // A late source or screenshot response can refresh the cards while typing.
    await editor.evaluate(el => { el.setSelectionRange(2, 5); renderThreadBuilder(); });
    assert.deepEqual(await editor.evaluate(el => [el === document.activeElement, el.selectionStart, el.selectionEnd]),
      [true, 2, 5], "card refresh preserves keyboard focus and the selection");
    const preview = page.locator("#writingOutput");
    assert.equal(await preview.innerText(), draft, "the visible preview preserves the author's line breaks and literal text");
    assert.equal(await preview.locator("lunar").count(), 0);
    await page.locator('input[name="writingMode"][value="blog"]').check();
    assert.equal(await start.isVisible(), false, "the shortcut stays out of modes without a composer");
    await page.locator('input[name="writingMode"][value="tweet"]').check();
    assert.equal(await editor.inputValue(), draft);
    assert.equal(await preview.innerText(), draft);
    await editor.fill("");
    await page.locator('input[name="writingMode"][value="thread"]').check();
    await start.click();
    await page.keyboard.insertText("One.");
    assert.equal(await editor.inputValue(), "One.", "the empty thread has no editable credit seed");
    await page.locator("#addThreadTweet").click();
    const second = page.locator("[data-thread-text]").nth(1);
    assert.equal(await second.inputValue(), "", "the next post starts blank");
    await second.focus();
    await page.keyboard.insertText("Two.");
    await page.locator('input[name="writingMode"][value="tweet"]').check();
    assert.equal(await editor.inputValue(), "One.\n\nTwo.", "changing format preserves the second card");
    const long = Array.from({length: 12}, (_, i) => "Paragraph " + (i + 1) + ". More than a few words.").join("\n\n");
    await editor.fill("");
    await page.keyboard.insertText(long);
    assert.equal(await editor.inputValue(), long, "long pastes survive for editing");
    await page.locator('input[name="writingMode"][value="thread"]').check();
    await page.locator('input[name="writingMode"][value="tweet"]').check();
    assert.equal(await editor.inputValue(), long, "splitting a draft does not discard its last paragraphs");
    await editor.fill("One.");
    await page.locator("#addThreadTweet").click();
    const threadMode = page.locator('input[name="writingMode"][value="thread"]');
    assert.ok(await threadMode.isChecked(), "adding a post turns a single draft into a thread");
    await second.fill("Two.");
    assert.equal(await preview.innerText(), "One.\n\nTwo.", "both cards will be copied");
    await page.locator('input[name="writingMode"][value="tweet"]').check();
    await page.locator("#splitWritingDraft").click();
    assert.ok(await threadMode.isChecked(), "Split draft also switches to thread mode");
    assert.equal(await second.inputValue(), "Two.");
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "draft fits the viewport");
    // Leaving Studio in an agent-only mode must not strand a local writer.
    await page.locator('input[name="writingMode"][value="blog"]').check();
    await page.evaluate(() => { location.hash = "#item/moon?t=109"; });
    await page.locator("#yoinkWriteFrom").click();
    await page.waitForFunction(() => state.activeTab === "writing" &&
      document.querySelector("#writingPreviewSource").textContent.includes("Moon Base episode"));
    assert.ok(await page.locator("#generateWriting").isDisabled());
    assert.ok(await start.isVisible(), "Reader opens the manual composer without an agent");
    await start.click();
    assert.ok(await editor.evaluate(el => el === document.activeElement));
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.insertText("A second look at the rover.");
    assert.equal(await preview.innerText(), "A second look at the rover.");
    // Save a two-card draft and reopen in a fresh document. The source is
    // outside the new picker's first page. Typed Markdown must stay literal.
    await page.locator('input[name="writingMode"][value="thread"]').check();
    const full = "First **draft**.\n\n<moon> in shadow.";
    await page.evaluate(text => updateWritingComposerFromText(text), full);
    await page.locator("#saveWriting").click();
    await page.waitForFunction(() => localStorage.getItem("uoink.writingDraftId") === "19");
    assert.equal(savedDraft.yoink_id, "moon");
    assert.equal(savedDraft.body, full);
    await page.reload();
    await prepare();
    await page.evaluate(() => loadWriting());
    await page.waitForFunction(() => state.writingDraftId === 19, null, { timeout: 4000 });
    assert.match(await page.locator("#writingPreviewSource").innerText(), /Moon Base episode/);
    assert.ok(await page.locator('input[name="writingMode"][value="thread"]').isChecked());
    assert.equal(await page.locator("[data-thread-text]").count(), 2);
    assert.equal(await preview.innerText(), full);
    assert.equal(await preview.locator("strong, moon").count(), 0);
    await page.screenshot({ path: resolve(out, `draft-recovered-${theme}-${width}.png`) });
    // The server limits each source separately. A reserved slot can still be
    // released. It has not started a capture and must not spend the day.
    await page.locator("[data-tab-button=sources]").click();
    await page.waitForFunction(() => !state.standingSourcesLoading);
    const totals = await page.evaluate(() => {
      const source = (label, charged, reserved) => ({
        source_id: "src_" + label.repeat(64), display_name: "Channel " + label,
        kind: "youtube_channel", consent_state: "on", revision: 2,
        capture_outcome: reserved ? "in_flight" : charged === 10 ? "allowance_exhausted" : "settled_failed",
        canonical_url: "https://www.youtube.com/channel/UC1234567890abcdefghijkl",
        allowance: { cap: 10, charged, reserved, remaining: 10 - charged - reserved }
      });
      state.standingSources = [source("a", 9, 1), source("b", 7, 0), source("c", 10, 0)];
      renderStandingSubscriptions();
      return {
        started: els.standingDailyStarts.textContent,
        reserved: els.standingDailyReserved?.textContent,
        cards: Array.from(els.standingSubscriptionList.querySelectorAll(".allowance-box"), el => el.innerText)
      };
    });
    assert.equal(totals.started, "26", "do not show 27 / 10 across three separate daily limits");
    assert.equal(totals.reserved, "1");
    assert.equal(totals.cards.length, 3);
    assert.match(totals.cards[0], /9 \/ 10 starts used/);
    assert.match(totals.cards[0], /1 reserved/);
    assert.doesNotMatch(totals.cards[0], /until next UTC day/);
    assert.match(totals.cards[1], /3 starts remaining/);
    assert.match(totals.cards[2], /Starts paused until next UTC day/);
    await page.locator("#standingSummaryBar").scrollIntoViewIfNeeded();
    await page.screenshot({ path: resolve(out, `sources-starts-${theme}-${width}.png`) });
    const meter = page.locator(".allowance-box").first();
    const checkMeter = async (w) => {
      await meter.evaluate(el => el.scrollIntoView({ block: "center", behavior: "instant" }));
      await page.screenshot({ path: resolve(out, `source-card-${theme}-${w}.png`) });
      const overflow = await page.locator("#standingSubscriptionList .subscription-card").first().evaluate(card => {
        const outer = card.getBoundingClientRect();
          const inside = card.querySelector(".enrollment-allowance-grid").getBoundingClientRect();
        return [card, ...card.querySelectorAll(".subscription-card-head h3, button, .allowance-box, .enrollment-box, .meter-value, .source-url, .consent-pill, .subscription-badges span, .consent-desc")].filter(el => {
          const r = el.getBoundingClientRect();
          const bounds = el === card ? outer : inside;
          return r.width > 0 && (r.left < Math.max(0, bounds.left) - 1 || r.right > Math.min(innerWidth, bounds.right) + 1);
        }).map(el => el.className);
      });
      assert.deepEqual(overflow, [], `standing source controls fit the card at ${w}px`);
    };
    await checkMeter(width);
    if (width === 390) {
      await page.setViewportSize({ width: 320, height: 760 });
      await checkMeter(320);
    }
    const fill = () => meter.evaluate(el => {
      const w = el.querySelector(".meter-progress").getBoundingClientRect().width;
      return Math.round(el.querySelector(".meter-progress-bar").getBoundingClientRect().width * 100 / w);
    });
    assert.equal(await fill(), 90, "the used bar matches started captures, not reserved slots");
    await page.evaluate(() => {
      const src = state.standingSources[0];
      src.allowance = { cap: 10, charged: 9, reserved: 0, remaining: 1 };
      src.capture_outcome = "released";
      renderStandingSubscriptions();
    });
    assert.equal(await fill(), 90, "a release changes available capacity without rolling back a start");
    assert.equal(await page.locator("#standingDailyStarts").textContent(), "26");
    assert.equal(await page.locator("#standingDailyReserved").textContent(), "0");
    assert.match(await meter.innerText(), /1 start remaining today/);
    await page.evaluate(() => { state.standingSources = []; renderStandingSubscriptions(); });
    assert.equal(await page.locator("#standingDailyStarts").textContent(), "0");
    assert.equal(await page.locator("#standingDailyReserved").textContent(), "0");
    combinations++;
    await context.close();
  }
  assert.deepEqual(errors, [], "no browser errors");
  assert.deepEqual(remote, [], "no remote requests");
  console.log(`PASS Library search browser: ${combinations} viewport/theme combinations; evidence ${out}`);
} finally {
  await browser.close();
}
