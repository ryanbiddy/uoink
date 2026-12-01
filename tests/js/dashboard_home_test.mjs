import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const html = readFileSync(new URL("../../assets/dashboard/index.html", import.meta.url), "utf8");
const source = html.slice(html.indexOf("function homeStep("), html.indexOf("function resetLibraryFilters("));

for (const [label, count, status, expected] of [
  ["first save", 0, { ai: { seen: [] } }, "first-save"],
  ["empty with AI already seen", 0, { ai: { seen: [{}] } }, "first-save"],
  ["saved with only an installed client", 2, { ai: { seen: [], detected: [{}] } }, "connect-ai"],
  ["both done", 2, { ai: { seen: [{ name: "cursor" }] } }, "library"],
  ["large library", 1001, { ai: { seen: [{}] } }, "library"],
  ["status 404", 2, null, "library"],
  ["empty library with status 404", 0, null, "first-save"],
  ["incomplete status", 2, { ai: {} }, "library"],
]) {
  test(label, async () => {
    let hidden = true;
    let requests = 0;
    let filtered = false;
    let response = status;
    let now = 100_000;
    const context = vm.createContext({
      state: { activeTab: "library", corpusTotal: count, libraryState: count ? "matches" : "empty_corpus" },
      Date: { now: () => now },
      hasLibraryFilters: () => filtered,
      document: { getElementById(id) {
        assert.equal(id, "homeConnectAi");
        return { classList: { toggle(name, value) { assert.equal(name, "hidden"); hidden = value; } } };
      } },
      authFetch: async path => {
        assert.equal(path, "/setup/status");
        requests++;
        if (!status) throw Object.assign(Error("HTTP 404"), { status: 404 });
        return response;
      },
    });
    await vm.runInContext(source + "refreshHomeConnection()", context);
    assert.equal(vm.runInContext("homeStep(state.corpusTotal, state.seenClients)", context), expected);
    assert.equal(hidden, expected !== "connect-ai");
    if (expected === "connect-ai") {
      filtered = true;
      vm.runInContext("renderHomeConnection()", context);
      assert.equal(hidden, true, "a search keeps its results first");
      filtered = false;
      response = { ai: { seen: [{ name: "cursor" }] } };
      now += 60_000;
      await vm.runInContext("refreshHomeConnection()", context);
      assert.equal(hidden, true, "the prompt clears when a client checks in");
    }
    if (!count || !status) {
      now += 60_000;
      await vm.runInContext("refreshHomeConnection()", context);
      assert.equal(requests, count ? 1 : 0);
    }
  });
}

for (const failure of ["malformed", 429, 500]) {
  test("connection status limits focus requests after " + failure, async () => {
    let now = 100_000;
    let requests = 0;
    const state = { activeTab: "settings", corpusTotal: 2, libraryState: "matches" };
    const context = vm.createContext({
      state, Date: { now: () => now }, hasLibraryFilters: () => false,
      document: { getElementById: () => ({ classList: { toggle() {} } }) },
      authFetch: async () => {
        requests++;
        if (failure === "malformed") return { ai: { seen: {} } };
        throw Object.assign(Error("status unavailable"), { status: failure });
      },
    });
    vm.runInContext(source, context);
    const focus = () => vm.runInContext("refreshHomeConnection()", context);
    await focus();
    assert.equal(requests, 0);
    state.activeTab = "library";
    await focus();
    now += 1000;
    await focus();
    assert.equal(requests, 1);
    for (let i = 0; i < 6; i++) {
      now += 60_000;
      await focus();
    }
    assert.equal(requests, 3);
  });
}

