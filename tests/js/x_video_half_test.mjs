// 3.19.1: the extension's right-click save of an X post (/extract/any) says
// what happened to the post's video when that half was queued or failed,
// instead of a plain "Uoinked". No network: fetch is a stub.
// Run directly:  node tests/js/x_video_half_test.mjs
import assert from "node:assert/strict";
import test from "node:test";
import { jsonResponse, makeEnv, settle } from "./ext_fake_env.mjs";

const X_URL = "https://x.com/someone/status/1720000000000000000";

async function rightClickSave(answer) {
  const calls = [];
  const env = makeEnv({
    fetch: async (url, init) => {
      const path = new URL(url).pathname;
      calls.push(path);
      if (path === "/token") return jsonResponse({ token: "test-token" });
      if (path === "/health") return jsonResponse({ ok: true });
      if (path === "/queue/status") return jsonResponse({ ok: true, pending: [], pending_count: 0, running_count: 0 });
      if (path === "/extract/any") return jsonResponse(answer);
      if (path === "/engagement/log") return jsonResponse({ ok: true });
      throw new TypeError("Failed to fetch");
    },
    onSend: (msg) => (msg && msg.target === "offscreen" ? { ok: true } : undefined),
  });
  env.load("background.js");
  await settle();
  await env.clickContextMenu({ menuItemId: "stc-extract-link", linkUrl: X_URL }, { id: 3, url: X_URL });
  await settle(300);
  assert.ok(calls.includes("/extract/any"), `the right-click save asked the helper: ${calls}`);
  return env.notifications.map((n) => n.message || "");
}

const TEXT = { ok: true, video_id: "x_saved", title: "@someone: a post", tweets_captured: 1,
  folder: "X/someone-1", yoink_md: "# @someone", metadata: { has_video: true } };

test("a queued video half is named in the notification", async () => {
  const messages = await rightClickSave({ ...TEXT,
    video: { ok: true, queued: true, reason: "capture_busy", pending_id: 4 } });
  assert.ok(messages.some((m) => /Saved 1 post\. Video: Queued - another save is still running/.test(m)), messages);
  assert.ok(!messages.some((m) => /Uoinked/.test(m)), messages);
});

test("a failed video half says why", async () => {
  const messages = await rightClickSave({ ...TEXT, video: { ok: false, error: "X refused the video download." } });
  assert.ok(messages.some((m) => /Saved 1 post\. Video: .*X refused the video download/.test(m)), messages);
});

test("the popup shows a capture_busy row as waiting behind another save", async () => {
  const { readFileSync } = await import("node:fs");
  const vm = await import("node:vm");
  const ctx = vm.createContext({});
  vm.runInContext(readFileSync(new URL("../../extension/lib/popup-captures.js", import.meta.url), "utf8"), ctx);
  const busy = ctx.PopupCaptures.steps({ status: "pending", reason: "capture_busy", last_error: null });
  assert.equal(busy.label, "Waiting · another save is running");
  assert.equal(busy.failed, false);
  const plain = ctx.PopupCaptures.steps({ status: "pending" });
  assert.equal(plain.label, "Waiting · one YouTube capture at a time");
});
