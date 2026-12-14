// The dashboard paste box and an X post: the text saves first, and a video in
// the post is queued with a second /extract request for the same link.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const page = readFileSync(new URL("../../assets/dashboard/index.html", import.meta.url), "utf8");
const start = page.indexOf("    // An X post saves as text first (/extract/x).");
const end = page.indexOf("    // Permission and capture are separate clicks.", start);
assert.ok(start > 0 && end > start, "runUniversalCapture is in the dashboard");
const source = page.slice(start, end);
const urlStart = page.indexOf("    function captureRequestUrl(");
const urlEnd = page.indexOf("    async function detectCaptureUrl(", urlStart);
assert.ok(urlStart > 0 && urlEnd > urlStart, "captureRequestUrl is in the dashboard");
const urlSource = page.slice(urlStart, urlEnd);
const URL_X = "https://x.com/example/status/1790000000000000000";

const copyStart = page.indexOf("    function libraryFailureCopy(");
const copyEnd = page.indexOf("    // A failed capture is not a library hit", copyStart);
const copySource = page.slice(copyStart, copyEnd);
assert.ok(copyStart > 0 && copyEnd > copyStart);

function refusal(code) {
  return Object.assign(new Error("refused"), { data: { ok: false, code, error: "refused" } });
}

async function run({ source: kind = "x_video", endpoint = "/extract/x", replies, during = null }) {
  const calls = [], toasts = [], refreshed = [];
  const button = { disabled: false, textContent: "Uoink it", setAttribute() {}, removeAttribute() {} };
  const context = vm.createContext({
    URL,
    universalState: { source: kind, endpoint, payloadKey: "url", canonical: URL_X, label: "X post",
      busy: false, allowHost: "", allowBusy: false },
    els: { universalCaptureInput: { value: URL_X }, universalCaptureButton: button, universalCaptureNote: {} },
    authFetch: async (path, opts) => {
      calls.push({ path, body: JSON.parse(opts.body) });
      if (during) during(context.universalState, context.els.universalCaptureInput);
      const reply = replies[path];
      if (reply instanceof Error) throw reply;
      return reply;
    },
    showToast: (text) => toasts.push(text),
    dashboardScreenshotInterval: () => 30,
    translateMachineMessage: (text) => `translated: ${text}`,
    PODCAST_FEED_SAVED_COPY: "feed saved", loadStandingSubscriptions: async () => {},
    resetUniversalCapture() {}, loadResume() {}, refreshActivity() {},
    async loadLibrary(opts) { refreshed.push(["library", opts.reset]); },
    async loadLibraryFacets() { refreshed.push(["filters"]); },
    urlHostname: () => "x.com", setUniversalAllowHost() {}, allowlistWallCopy: () => "",
  });
  vm.runInContext(urlSource + copySource + source, context);
  await context.runUniversalCapture();
  assert.equal(context.universalState.busy, false);
  return { calls, toasts, refreshed, input: context.els.universalCaptureInput.value, note: context.els.universalCaptureNote.textContent };
}

const video = { path: "/extract", body: { url: URL_X, interval: 30 } };
const text = { path: "/extract/x", body: { url: URL_X } };

// A post with a video: text, then the video for the same link.
let got = await run({ replies: {
  "/extract/x": { ok: true, tweets_captured: 2, metadata: { has_video: true } }, "/extract": { ok: true, queued: true } } });
assert.deepEqual(got.calls, [text, video]);
assert.deepEqual(got.toasts, ["Saved 2 posts and queued its video. Track it in Activity."]);

// /extract can finish the video before it answers: then nothing is "queued".
got = await run({ replies: {
  "/extract/x": { ok: true, tweets_captured: 1, metadata: { has_video: true } }, "/extract": { ok: true, folder: "X/clip", screenshot_count: 4 } } });
assert.deepEqual(got.toasts, ["Saved 1 post and captured its video."]);

// The video sits on an earlier post of the thread: ask for that post.
const PARENT = "https://x.com/example/status/1790000000000000001";
got = await run({ replies: { "/extract": { ok: true, queued: true }, "/extract/x": { ok: true, tweets_captured: 2, metadata: { has_video: true,
  x_capture: { posts: [{ id: "1790000000000000001", url: PARENT, media: [{ type: "video" }] },
    { id: "1790000000000000000", url: URL_X, media: [{ type: "photo" }] }] } } } } });
assert.deepEqual(got.calls, [text, { path: "/extract", body: { url: PARENT, interval: 30 } }]);

// A post that only links to an X Article reports no post count: no "1 post".
got = await run({ replies: { "/extract/x": { ok: true, title: "An article", image_count: 2, metadata: {} } } });
assert.deepEqual(got.toasts, ["Saved it to your library."]);

// A new paste changes the box's state while the save is in flight: the
// message still belongs to the X post that was sent.
got = await run({ replies: { "/extract/x": { ok: true, tweets_captured: 1, metadata: {} } }, during: (state) => { state.source = "podcast_feed"; } });
assert.deepEqual(got.toasts, ["Saved 1 post to your library."]);

// A post with no video: one request, no video job.
got = await run({ replies: { "/extract/x": { ok: true, tweets_captured: 1, metadata: { has_video: false } } } });
assert.deepEqual(got.calls, [text]);
assert.deepEqual(got.toasts, ["Saved 1 post to your library."]);

// The text saved but the video could not be queued: say both.
got = await run({ replies: {
  "/extract/x": { ok: true, tweets_captured: 1, metadata: { has_video: true } }, "/extract": new Error("queue_full") } });
assert.deepEqual(got.calls, [text, video]);
assert.deepEqual(got.toasts, ["Saved 1 post. Video: translated: queue_full"]);

// A video post with no words, or text capture switched off: save the video.
for (const code of ["empty", "disabled"]) {
  got = await run({ replies: { "/extract/x": refusal(code), "/extract": { ok: true, queued: true } } });
  assert.deepEqual(got.calls, [text, video], code);
  assert.deepEqual(got.toasts, ["Uoinking the video from that X post. Track it in Activity."], code);
}

// X refused the post: the real message, and no video request.
got = await run({ replies: { "/extract/x": refusal("not_found") } });
assert.deepEqual(got.calls, [text]);
assert.deepEqual(got.toasts, ["translated: refused"]);

// A finished save must appear when going straight back to Library.
// No background job is left to refresh the count.
for (const [kind, endpoint] of [["web_page", "/extract/page"], ["reddit_thread", "/extract/reddit"], ["x_video", "/extract/x"],
  ["x_article", "/extract/page"], ["hn_thread", "/extract/page"]]) {
  for (const idField of ["video_id", "item_id"]) {
    got = await run({ source: kind, endpoint,
      replies: { [endpoint]: { ok: true, [idField]: "item-1", title: "Moon Formation", metadata: {} } } });
    assert.deepEqual(got.refreshed, [["library", true], ["filters"]], kind);
    assert.equal(got.calls.length, 1);
    assert.match(got.toasts[0], /^Saved /);
    if (kind === "hn_thread") assert.match(got.toasts[0], /Saved the thread/);
    assert.doesNotMatch(got.toasts[0], /Track it in Activity/);
  }
}
got = await run({ source: "web_page", endpoint: "/extract/page", replies: {
  "/extract/page": { ok: true, queued: true, pending_id: 14, video_id: "page-waiting" } } });
assert.deepEqual(got.refreshed, []);
assert.match(got.toasts[0], /Track it in Activity/);
got = await run({ source: "web_page", endpoint: "/extract/page", replies: {
  "/extract/page": refusal("page_redirect") } });
assert.deepEqual(got.refreshed, []);

// A slow article can finish while the user has already pasted the next link.
got = await run({ source: "web_page", endpoint: "/extract/page",
  replies: { "/extract/page": { ok: true, item_id: "item-2" } },
  during: (_state, input) => { input.value = "https://example.org/next"; } });
assert.equal(got.input, "https://example.org/next");
assert.deepEqual(got.refreshed, [["library", true], ["filters"]]);

// A response with no saved item keeps one request and the old message.
got = await run({ source: "web_page", endpoint: "/extract/page",
  replies: { "/extract/page": { ok: true, metadata: { has_video: true } } } });
assert.deepEqual(got.calls, [{ path: "/extract/page", body: { url: URL_X } }]);
assert.deepEqual(got.toasts, ["Uoinking that x post. Track it in Activity."]);

const libraryStart = page.indexOf("    function failLibraryRun(");
const libraryEnd = page.indexOf("    // A Set whose keys", libraryStart);
const destination = "https://other.example.net/" + "a".repeat(156);
const refusals = [
  { code: "reddit_blocked", error: "Reddit refused this request (429). Reddit blocks automatic reads on many networks and restricts private or quarantined threads. Open it in your browser. If you can read it, right-click the page and choose 'Uoink this page' to save it." },
  { code: "page_redirect", error: `This page moved to ${destination}. Save that link instead, or allow other.example.net first.`, redirect_url: destination },
  { code: "page_redirect", error: "This page has a redirect loop." },
];
for (const data of refusals) {
  const refusal = Object.assign(new Error(data.error), { data });
  const ctx = vm.createContext({
    URL,
    translateMachineMessage: () => "Uoink couldn't finish this one. Details are tucked below.",
    els: { libraryCaptureNote: {} }, renderLibraryCaptures() {}, refreshActivity() {},
  });
  const setter = page.match(/    function setLibraryCaptureNote\(text\) \{[\s\S]*?\n    \}/)[0];
  vm.runInContext(urlSource + copySource + setter + page.slice(libraryStart, libraryEnd), ctx);
  const row = { label: "Capture", url: URL_X };
  ctx.failLibraryRun(row, refusal);
  assert.equal(ctx.libraryFailureCopy(data, URL_X).reason, data.error);
  assert.equal(row.reason, data.error);
  const note = data.redirect_url ? data.error + "\n" + data.redirect_url : data.error;
  assert.equal(ctx.els.libraryCaptureNote.textContent, note);
  const endpoint = data.code === "reddit_blocked" ? "/extract/reddit" : "/extract/page";
  got = await run({ source: data.code === "reddit_blocked" ? "reddit_thread" : "web_page",
    endpoint, replies: { [endpoint]: refusal } });
  assert.equal(got.note, note);
  assert.equal(got.calls.length, 1);
}
for (const selector of [".library-capture-note", ".universal-capture-note"]) {
  const css = page.slice(page.indexOf(selector + " {")).split("}")[0];
  assert.match(css, /overflow-wrap:\s*anywhere/);
}
// The failed row repeats the reason, long destination included: it must wrap
// inside a narrow row, not push past it.
const ruleFor = (selector) => {
  const at = page.indexOf("\n    " + selector + " {");
  assert.ok(at > 0, `${selector} has its own rule`);
  return page.slice(at).split("}")[0];
};
assert.match(ruleFor(".row-state"), /min-width:\s*0/);
assert.match(ruleFor(".state-detail"), /min-width:\s*0/);
assert.match(ruleFor(".state-detail"), /overflow-wrap:\s*anywhere/);
console.log("ok  both paste boxes keep the full helper message and copyable destination");

console.log("ok  universal capture queues the video of an X post");

// Activity's Retry on a failed X row: that row is the video (the text route
// makes no Activity row), so the retry goes to /extract, not back to the text.
{
  const from = page.indexOf("    async function actOnActivityFailure(action, mode = \"\") {");
  const to = page.indexOf("    function normalizePhase(value) {", from);
  assert.ok(from > 0 && to > from, "actOnActivityFailure is in the dashboard");
  const retry = async (detected, row) => {
    const calls = [], toasts = [];
    const context = vm.createContext({
      URL,
      state: { activityActionBusy: false, activityFailureKey: "k", queue: {} },
      selectedActivityFailure: () => ({ key: "k", model: { failed: true }, pending: null, row }),
      document: { getElementById: () => ({ textContent: "" }) },
      renderCaptureFailure() {}, closeCaptureFailure() {}, renderQueue() {}, refreshActivity: async () => {},
      normalizedStatus: () => "", libraryFailureCopy: () => ({ reason: "failed" }),
      detectCaptureUrl: async () => detected,
      authFetch: async (path, opts) => { calls.push({ path, body: JSON.parse(opts.body) }); return { ok: true }; },
      showToast: (message) => toasts.push(message),
    });
    vm.runInContext(urlSource + page.slice(from, to), context);
    await context.actOnActivityFailure("retry");
    return { calls, toasts };
  };
  let out = await retry({ ok: true, source: "x_video", endpoint: "/extract/x", payload_key: "url", canonical: URL_X }, { source_url: URL_X });
  assert.deepEqual(out.calls, [{ path: "/extract", body: { url: URL_X, interval: 30, long_video_mode: "full" } }]);
  assert.deepEqual(out.toasts, ["Retry accepted. Activity will update as it runs."]);
  const PAGE_URL = "https://www.example.com/post";
  out = await retry({ ok: true, source: "web_page", endpoint: "/extract/page", payload_key: "url", canonical: PAGE_URL }, { source_url: PAGE_URL });
  assert.deepEqual(out.calls, [{ path: "/extract/page", body: { url: PAGE_URL } }]);
}
console.log("ok  Activity retries the video of a failed X row");
