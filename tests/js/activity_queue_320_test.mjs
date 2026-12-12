// No helper or real network. Exercise the shipped script, including authFetch.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
const html = readFileSync(new URL("../../assets/dashboard/index.html", import.meta.url), "utf8");
const script = html.split("<script>")[1].split("    init().catch(")[0];
let checks = 0;
function check(value, message) { checks++; assert.ok(value, message); }
function same(actual, expected, message) { checks++; assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected, message); }
const settle = async () => { for (let i = 0; i < 12; i++) await new Promise(setImmediate); };
const today = new Date().toISOString();
const yesterday = new Date(Date.now() - 86400000).toISOString();
const video = "https://www.youtube.com/watch?v=abcdefghijk";
const failed = (extra = {}) => ({ id: "j1", kind: "single", title: "A failed capture", state: "failed", source_url: video,
  failure_phase: "download", phase: "done", completed_at: today, error_detail: "ERROR: [youtube] abcdefghijk: HTTP Error 429", ...extra });
const pending = (extra = {}) => ({ pending_id: 7, status: "pending", url: video, attempt_count: 0,
  retry_after: new Date(Date.now() + 60000).toISOString(), ...extra });

function makePage() {
  const elements = new Map();
  const listeners = {};
  const document = { activeElement: null, querySelector: () => null, querySelectorAll: () => [],
    addEventListener: (type, fn) => { (listeners[type] ||= []).push(fn); } };
  const element = (id = "") => ({ id, innerHTML: "", textContent: "", value: "", disabled: false, hidden: false,
    dataset: {}, style: {}, open: false, isConnected: true, handlers: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute() {}, removeAttribute() {}, getAttribute() { return ""; },
    querySelectorAll() { return []; }, querySelector() { return null; }, closest() { return null; },
    addEventListener(type, fn) { (this.handlers[type] ||= []).push(fn); },
    focus() { document.activeElement = this; }, showModal() { this.open = true; }, close() { this.open = false; },
    scrollIntoView() {}, contains() { return false; } });
  document.getElementById = (id) => { if (!elements.has(id)) elements.set(id, element(id)); return elements.get(id); };
  document.createElement = () => element();
  document.body = element("body"); document.documentElement = element("html");
  const storage = new Map();
  const localStorage = { getItem: (k) => storage.get(k) || null, setItem: (k, v) => storage.set(k, v) };
  const requests = [];
  const helper = { jobs: [], queue: { pending: [] }, fail: "", hold: null, detect: { ok: true, endpoint: "/extract", canonical: video } };
  const fetch = async (path, options = {}) => {
    const body = options.body ? JSON.parse(options.body) : null;
    requests.push({ path, body, options });
    let data = path === "/token" ? { ok: true, token: "fixture" } : path === "/jobs" ? { jobs: helper.jobs }
      : path === "/queue/status" ? helper.queue : path.startsWith("/detect") ? helper.detect : { ok: true };
    if (helper.hold && path === helper.hold.path) await helper.hold.promise;
    if (path === helper.fail) data = { ok: false, error: "Fixture request refused" };
    return { ok: data.ok !== false, status: data.ok === false ? 409 : 200, json: async () => data, text: async () => JSON.stringify(data) };
  };
  const window = { addEventListener() {}, matchMedia: () => ({ matches: false }), location: { hash: "#activity" } };
  const ctx = { document, window, location: window.location, navigator: {}, localStorage, sessionStorage: localStorage,
    fetch, console, URL, URLSearchParams, TextDecoder, setTimeout: () => 1, clearTimeout() {}, setInterval: () => 1,
    clearInterval() {}, requestAnimationFrame() {}, CSS: { escape: (s) => s } };
  vm.createContext(ctx);
  vm.runInContext(script + `\n;globalThis.page = { state, els, activitySteps, activityEntries, activityRowHtml,
    activityLastError, activityRetrySchedule, libraryCaptureItems, renderQueue, openCaptureFailure, closeCaptureFailure,
    actOnActivityFailure, handleJobsStreamEvent, wireEvents, activityRemovalKey };`, ctx);
  const page = ctx.page;
  // Background library refresh is unrelated to these rows and can only see
  // the fake helper anyway; suppress its rendering, not Activity behaviour.
  vm.runInContext('loadLibrary = async () => {}; loadLibraryFacets = async () => {};', ctx);
  page.state.activeTab = "activity";
  return { ...page, get: document.getElementById, document, requests, helper, storage, ctx };
}

const cases = {
  retry_has_a_route() {
    const p = makePage();
    p.renderQueue({ recent_failed: [pending({ status: "failed", source: "cli", attempt_count: 5,
      last_error_code: "gave_up", last_error: "No connection" })] });
    const row = p.get("attentionRows").innerHTML;
    check(/data-activity-detail=[^>]+>Details and retry</.test(row), "row points to the retry control in the dialog");
    const missing = failed({ source_url: "" });
    check(!p.activityRetrySchedule({row: missing}).includes("You can retry now"),
      "a job with no pending ID and no original URL never promises an impossible retry");
  },
  recent_failure() {
    const p = makePage();
    const row = pending({ status: "failed", queue_state: "failed", source: "cli", title: "Article unavailable",
      last_error: "The page returned 404.", attempt_count: 1, queued_at: today });
    p.renderQueue({ pending: [], recent_failed: [row] });
    same(p.state.activityEntries.length, 1, "recent queue failures remain visible without a job");
    same(p.state.activityEntries[0].group, "attention", "terminal queue failures need attention");
    check(p.get("attentionRows").innerHTML.includes("Article unavailable"), "failed title visible");
  },
  duplicates() {
    const p = makePage();
    const row = pending({ status: "failed", source: "cli", attempt_count: 5, last_error: "Network unavailable" });
    p.renderQueue({ pending: [row], recent_failed: [{ ...row }] });
    same(p.state.activityEntries.length, 1, "pending and recent failure snapshots deduplicate by queue ID");
  },
  waiting_reason() {
    const p = makePage();
    p.renderQueue({ pending: [pending({ queue_state: "waiting", source: "cli", source_type: "video",
      reason: "rate_limited", shelf: "Research", detail: "light", last_error: null, queued_at: today })] });
    const row = p.get("queueRows").innerHTML;
    check(row.includes("YouTube asked Uoink to slow down"), "waiting shows the actual rate-limit reason");
    check(row.includes("Research") && /[Rr]etr(y|ies)|[Ss]tarts/.test(row), "waiting includes shelf and retry timing");
    check(!row.includes("Failed") && !row.includes("activity-failed-label"), "pre-admission wait is not a failed capture");
  },
  page_waiting() {
    const p = makePage();
    p.renderQueue({ pending: [pending({ queue_state: "waiting", source: "cli", source_type: "web_page",
      url: "https://example.test/article", reason: "network", title: "Research article", queued_at: today })] });
    const row = p.get("queueRows").innerHTML;
    check(!row.includes("YouTube"), "web pages never claim a YouTube slot");
    check(/network|connect|reach/i.test(row), "page waiting explains the network problem");
  },
  publishing() {
    const p = makePage();
    p.renderQueue({ pending: [pending({ status: "publishing", queue_state: "running", source: "cli",
      title: "Finishing the saved article", phase: "publish", queued_at: today })] });
    same(p.state.activityEntries[0].group, "progress", "publishing remains in progress");
    const row = p.get("queueRows").innerHTML;
    check(row.includes("Saving"), "publishing names the save step");
    check(!row.includes("data-cancel"), "publication cannot be cancelled");
    check(p.get("cancelAll").disabled, "publication is excluded from cancel-all");
  },
  explicit_attempt_budget() {
    const p = makePage();
    const queued = pending({ source: "cli", queue_state: "waiting", attempt_count: 3, reason: "network" });
    const text = p.activityRetrySchedule({ row: failed(), pending: queued });
    check(text.includes("Retries on its own at"), "third explicit failure still has automatic retries");
    check(!text.includes("requested retry") && !text.includes("gave up"), "explicit budget is five, not three");
    check(/2 .*attempt|2 .*retr/.test(text), "remaining automatic attempts are accurate");
  },
  paused_queue() {
    const p = makePage();
    p.renderQueue({ pending: [pending({ source: "cli", queue_state: "waiting" })], paused: true });
    check(/paused/i.test(p.get("queueMeta").textContent), "paused queue is explained beside the list");
  },
  library_failure_identity() {
    const p = makePage();
    const row = pending({ status: "failed", url: "https://example.test/page", source: "web_page",
      last_error: "The page is unavailable.", updated_at: today });
    p.state.queue = { pending: [], recent_failed: [row, { ...row }] };
    same(p.libraryCaptureItems().map(item => item.tone), ["fail"], "a recent page failure appears once in Library");
    p.state.jobs = [failed({ source_url: row.url })];
    same(p.libraryCaptureItems().length, 1, "Library merges queue and job identities for pages");
    p.renderQueue(p.state.queue);
    same(p.state.activityEntries.length, 1, "Activity merges the same page failure");
  },
  legacy_wait_with_last_error() {
    const p = makePage();
    p.state.queue = { pending: [pending({ last_error: "youtube_rate_limit", queue_state: "waiting" })] };
    p.renderQueue(p.state.queue);
    check(/Waiting/.test(p.get("queueRows").innerHTML), "legacy refusal stays in the waiting row");
    p.openCaptureFailure(p.state.activityEntries[0].key, p.get("trigger"));
    check(/429/.test(p.get("captureFailureError").textContent), "the last refusal remains available");
    same(p.libraryCaptureItems()[0].tone, "wait", "legacy waiting is current work in Library too");
  },
  explicit_wait_with_previous_job() {
    const p = makePage();
    p.state.jobs = [failed({ retry_exhausted: true, attempt_count: 3 })];
    const queued = pending({ source: "youtube_video", queue_state: "waiting", reason: "network",
      attempt_count: 1, shelf: "Field notes", detail: "light", queued_at: today });
    p.state.queue = { pending: [queued] };
    p.renderQueue(p.state.queue);
    const html = p.get("queueRows").innerHTML;
    check(html.includes("Field notes") && /light/i.test(html), "the current queue request retains its destination and detail");
    check(/4 .*attempt|4 .*retr/.test(html), "old exhausted job cannot override the current five-attempt budget");
    check(html.includes("data-activity-detail"), "previous failure remains reachable");
    p.openCaptureFailure(p.state.activityEntries[0].key, p.get("trigger"));
    check(/429/.test(p.get("captureFailureError").textContent), "merged drawer retains the job error");
    check(!/gave up/.test(p.get("captureFailureReason").textContent), "old exhaustion does not contradict the current schedule in the drawer");
    same(p.libraryCaptureItems().map(item => item.tone), ["wait"], "Library lists the retry once");
  },
  terminal_budget() {
    const p = makePage();
    const stopped = pending({ status: "failed", source: "web_page", attempt_count: 5,
      last_error_code: "gave_up", last_error: "Network error." });
    p.renderQueue({ pending: [], recent_failed: [stopped] });
    p.openCaptureFailure("pending:7", p.get("trigger"));
    const schedule = p.get("captureFailureSchedule").textContent;
    check(/5 attempts/.test(schedule) && !/Retries on its own at/.test(schedule), "fifth failure ends automatic retries");
  },
  async publishing_with_job() {
    const p = makePage();
    p.wireEvents();
    p.state.jobs = p.helper.jobs = [failed({ state: "running", phase: "transcript" })];
    const saving = pending({ status: "publishing", queue_state: "running", source: "youtube_video" });
    p.state.queue = p.helper.queue = { pending: [saving] };
    p.renderQueue(p.state.queue);
    check(p.get("queueRows").innerHTML.includes("Saving") && !p.get("queueRows").innerHTML.includes("data-cancel"),
      "queue publication takes precedence over a cancellable job");
    check(p.get("cancelAll").disabled, "publishing job alone leaves Cancel all disabled");
    same(p.libraryCaptureItems().map(item => item.word), ["Saving"], "Library shows one publishing row");
    p.state.queue.pending.push(pending({ pending_id: 8, url: "https://example.test/page", source: "web_page" }));
    p.renderQueue(p.state.queue);
    await p.get("cancelAll").handlers.click[0]();
    same(p.requests.filter(r => r.path.includes("cancel")).map(r => [r.path, r.body]), [["/queue/cancel", { pending_id: 8 }]],
      "bulk cancel sends only cancellable entries");
  },
  publishing_after_old_failure() {
    const p = makePage();
    p.state.jobs = [failed(), failed({ id: "second", state: "running", phase: "download" })];
    p.renderQueue({ pending: [pending({ status: "publishing", source: "youtube_video" })] });
    same(p.state.activityEntries.length, 1, "an old failure cannot claim the publishing row from its running job");
    check(p.get("cancelAll").disabled && !p.get("queueRows").innerHTML.includes("data-cancel"), "both cancel paths respect publication");
  },
  page_failure_drawer() {
    const p = makePage();
    p.renderQueue({ recent_failed: [pending({ status: "failed", source: "web_page", url: "https://example.test/article" })] });
    p.openCaptureFailure("pending:7", p.get("trigger"));
    check(!p.get("captureFailureSteps").innerHTML.includes("YouTube"), "a page failure drawer does not describe a YouTube wait");
  },
};
let failedCases = 0;
for (const [name, run] of Object.entries(cases)) {
  try { await run(); console.log(`PASS ${name}`); }
  catch (error) { failedCases++; console.error(`FAIL ${name}: ${error.message}`); }
}
console.log(`${checks} checks; ${failedCases} failed cases`);
process.exitCode = failedCases ? 1 : 0;
