"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const key = "uoink.reader.v1";
  let invitation = location.hash.slice(1);
  if (location.hash) history.replaceState(null, "", "/");
  let token = "", offlineOnly = false, version = 0, items = [], timer, lastButton;
  const blobs = new Set();
  const shell = navigator.serviceWorker?.register("/offline.js").catch(() => null);
  // A successful claim consumes the invitation. Keep the key even if the browser
  // cannot clear the previous pairing’s copies. Only a clean key may read them.
  const pending = "pending:";
  try {
    const saved = sessionStorage.getItem(key) || localStorage.getItem(key) || "";
    token = saved.startsWith(pending) ? saved.slice(pending.length) : saved;
  } catch { /* session only */ }
  const text = (tag, value, cls) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value != null) node.textContent = value;
    return node;
  };
  function button(label, click, cls = "") {
    const b = text("button", label, cls);
    b.type = "button";
    b.addEventListener("click", click);
    return b;
  }
  function notice(message) {
    $("notice").textContent = message;
    clearTimeout(timer);
    timer = setTimeout(() => $("notice").textContent = "", 4800);
  }
  function screen(id) {
    for (const name of ["pair", "library", "reader"]) $(name).hidden = name !== id;
    $("foot").hidden = !token;
    $("confirmForget").hidden = true;
    if (id !== "reader") {
      for (const url of blobs) URL.revokeObjectURL(url);
      blobs.clear();
      $("details").replaceChildren();
    }
    if (id === "pair") {
      $("offer").hidden = !$("ask").hidden;
      $("mode").textContent = "Private reader";
      delete $("mode").dataset.state;
    }
  }
  function online(isOnline) {
    $("mode").dataset.state = isOnline ? "connected" : "offline";
    $("mode").textContent = isOnline ? "Connected" : "Offline copies";
    $("scope").textContent = isOnline ? "Offline copies" : "Try computer";
  }
  async function request(action, data, auth = token) {
    const controller = new AbortController();
    const deadline = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch("/api/" + action, {
        method: "POST", cache: "no-store", credentials: "omit", redirect: "error",
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + auth },
        body: JSON.stringify(data), signal: controller.signal,
      });
      const json = await response.json();
      if (response.status === 403 && json.code === "not_paired" && action !== "claim" && auth === token) {
        const cleared = await forget();
        if (cleared) notice("This phone lost access. Ask for a new invitation.");
      }
      if (!response.ok || !json.ok) throw Object.assign(new Error(json.error || "Please try again."), {code: json.code || "reader"});
      return json;
    } finally { clearTimeout(deadline); }
  }
  function readerRefused(error) {
    // AbortError has a numeric DOM code. A sleeping or paused computer can
    // still have kept text available. A refusal from the reader takes priority.
    if (error.code === "private_only") {
      notice("Check the private Tailscale connection. Your pairing is still here.");
      return false;
    }
    return typeof error.code === "string" && error.code !== "paused";
  }
  function remembered() {
    try { return !!token && localStorage.getItem(key) === token; }
    catch { return false; }
  }
  const textCopy = doc => ({...doc, media:[], cue_count:doc.cues.length});
  function stored(action, value) {
    return new Promise((resolve, reject) => {
      const open = indexedDB.open("uoink.private.text", 1);
      open.onupgradeneeded = () => open.result.createObjectStore("copies", {keyPath:"item_id"});
      open.onerror = () => reject(open.error);
      open.onsuccess = () => {
        const db = open.result;
        const tx = db.transaction("copies", ["get", "getAll"].includes(action) ? "readonly" : "readwrite");
        const store = tx.objectStore("copies");
        const result = value === undefined ? store[action]() : store[action](value);
        tx.oncomplete = () => { db.close(); resolve(result.result); };
        tx.onabort = () => { db.close(); reject(tx.error); };
      };
    });
  }
  async function forget() {
    ++version;
    token = invitation = "";
    offlineOnly = false;
    items = [];
    $("results").replaceChildren();
    $("words").value = "";
    $("clear").hidden = true;
    try { localStorage.removeItem(key); sessionStorage.removeItem(key); } catch { /* storage disabled */ }
    let cleared = true;
    try { await stored("clear"); }
    catch {
      cleared = false;
      notice("Clear site data in this browser to remove any offline copies.");
    }
    $("ask").hidden = false;
    screen("pair");
    return cleared;
  }
  $("connect").onclick = async () => {
    $("connect").disabled = true;
    try {
      const granted = await request("claim", {kind:"phone"}, invitation);
      invitation = "";
      token = granted.token;
      const remember = $("remember").checked;
      let clean = false;
      try {
        await stored("clear");
        clean = true;
      } catch { notice("Connected. Check browser storage before keeping text offline."); }
      try {
        localStorage.removeItem(key);
        sessionStorage.setItem(key, token);
        if (remember) {
          localStorage.setItem(key, clean ? token : pending + token);
          sessionStorage.removeItem(key);
        }
      } catch { notice("This browser may forget the connection when you leave."); }
      screen("library");
      await search();
    } catch {
      notice("The invitation expired or the computer is offline. Check your connection and scan a new code.");
    } finally { $("connect").disabled = false; }
  };
  $("forget").onclick = () => {
    $("confirmForget").hidden = false;
    $("erase").focus();
  };
  $("erase").onclick = forget;
  $("cancel").onclick = () => { $("confirmForget").hidden = true; $("forget").focus(); };
  const words = () => $("words").value.trim().toLowerCase().split(/\s+/u).filter(Boolean);
  const matches = (source, terms) => terms.every(term => source.toLowerCase().includes(term));
  function addResult(doc) {
    const b = button("", () => { lastButton = b; read(doc.item_id); }, "result");
    const timing = doc.cue_count === 1 ? "1 timed line" : doc.cue_count ? doc.cue_count + " timed lines" : "";
    const meta = [doc.channel, doc.kind, timing].filter(Boolean);
    if (doc.shelves.length) b.append(text("span", doc.shelves.join(" · "), "shelf"));
    b.append(text("strong", doc.title || "Untitled save"), text("span", meta.join(" · "), "meta"));
    const terms = words();
    const context = doc.passage || doc.cues?.find(c => terms.length && matches(c.text, terms));
    if (context?.text) {
      const excerpt = mark(context.text.slice(0, 180), terms);
      excerpt.className = "excerpt";
      if (context.start != null) excerpt.prepend(text("span", clock(context.start) + "  ", "stamp"));
      b.append(excerpt);
    }
    $("results").append(b);
  }
  async function search(next = false) {
    const ticket = ++version;
    const query = $("words").value.trim();
    $("more").hidden = true;
    if (!next) $("results").replaceChildren();
    $("count").textContent = "Searching…";
    let result;
    try {
      if (!offlineOnly) result = await request("search", {query, offset:next ? items.length : 0, limit:30});
    } catch (e) {
      if (ticket !== version) return;
      if (readerRefused(e)) { $("count").textContent = e.message; $("results").replaceChildren(); return; }
    }
    if (ticket !== version) return;
    if (!result) {
      next = false;
      const copies = remembered() ? await stored("getAll").catch(() => []) : [];
      if (ticket !== version) return;
      const found = copies.filter(doc => matches([doc.title, doc.channel, doc.body, ...doc.shelves,
        ...[...doc.cues, ...doc.notes, ...doc.comments].map(row => row.text)].join(" "), words()));
      result = {items:found, total:found.length};
      online(false);
      offlineOnly = true;
      if (!copies.length) $("count").textContent = "No offline copies yet.";
    } else online(true);
    if (!next) { items = []; $("results").replaceChildren(); }
    items.push(...result.items);
    if ($("count").textContent === "Searching…")
      $("count").textContent = result.total === 1 ? "1 save" : result.total + " saves";
    if (!result.total && query) $("results").append(text("p", "Try fewer words or search another shelf."));
    result.items.forEach(addResult);
    $("more").hidden = !result.has_more;
  }
  $("words").oninput = () => { $("clear").hidden = !$("words").value; };
  $("clear").onclick = () => {
    $("words").value = "";
    $("clear").hidden = true;
    $("words").focus();
    search();
  };
  $("search").onsubmit = e => { e.preventDefault(); search(); };
  $("more").onclick = () => search(true);
  $("scope").onclick = () => { offlineOnly = !offlineOnly; search(); };
  $("back").onclick = () => {
    ++version;
    screen("library");
    if (offlineOnly) search();
    if (lastButton?.isConnected) lastButton.focus();
    else $("words").focus();
  };
  function clock(s) {
    const seconds = Math.floor(s);
    return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
  }
  function link(doc, seconds) {
    if (!doc.url) return "";
    try {
      const url = new URL(doc.url);
      if (!/^https?:$/.test(url.protocol)) return "";
      if (seconds != null && /(^|\.)(youtube\.com|youtu\.be)$/.test(url.hostname)) {
        url.searchParams.set("t", Math.floor(seconds) + "s");
      }
      return url.href;
    } catch { return ""; }
  }
  function copy(doc, row) {
    const credit = [doc.title, row.start != null && clock(row.start), link(doc, row.start)].filter(Boolean).join(" · ");
    navigator.clipboard.writeText(row.text + "\n\n" + credit).then(
      () => notice("Passage and source copied."), () => notice("Select the passage to copy it manually.")
    );
  }
  function mark(line, terms) {
    const p = text("p");
    const phrase = terms.join(" ");
    const offset = phrase ? line.toLowerCase().indexOf(phrase) : -1;
    if (offset < 0) p.textContent = line;
    else p.append(line.slice(0, offset), text("mark", line.slice(offset, offset + phrase.length)), line.slice(offset + phrase.length));
    return p;
  }
  function disclosure(title, rows, target, asButton) {
    if (!rows.length) return;
    const group = text("details");
    group.append(text("summary", title + " · " + rows.length));
    let cursor = 0;
    const more = button("Show more", append);
    function append() {
      more.remove();
      const end = Math.min(rows.length, cursor + 30);
      for (; cursor < end; cursor++) group.append(asButton ? asButton(rows[cursor]) : text("p", rows[cursor].text));
      if (end < rows.length) group.append(more);
    }
    append();
    target.append(group);
  }
  function mediaButton(doc, file) {
    const container = text("div", "", "media-row");
    const size = file.size / (1024 * 1024);
    if (size > 64) {
      container.append(text("span", file.label + " · " + Math.ceil(size) + " MB. Open on a paired computer.", "small"));
      return container;
    }
    const open = button("Load " + file.label.toLowerCase() + " · " + size.toFixed(1) + " MB", async () => {
      const ticket = version;
      open.disabled = true;
      const pieces = [];
      try {
        for (let offset = 0; offset < file.size;) {
          const part = await request("media", {item_id:doc.item_id, key:file.key, device:file.device, offset});
          if (ticket !== version) return;
          const bytes = Uint8Array.from(atob(part.data), c => c.charCodeAt(0));
          if (part.key !== file.key || part.offset !== offset || part.size !== file.size ||
              !bytes.length || offset + bytes.length > file.size) throw new Error();
          pieces.push(bytes);
          offset += bytes.length;
          open.textContent = "Loading " + Math.round(offset / file.size * 100) + "%";
        }
        const tag = file.mime.startsWith("image/") ? "img" : file.mime.startsWith("audio/") ? "audio" : "video";
        const element = text(tag);
        const src = URL.createObjectURL(new Blob(pieces, {type:file.mime}));
        blobs.add(src);
        element.controls = true;
        element.alt = file.label;
        element.src = src;
        container.replaceChildren(element);
      } catch {
        open.disabled = false;
        open.textContent = "Try " + file.label.toLowerCase() + " again";
        notice("Keep the source computer awake to load this file.");
      }
    });
    container.append(open);
    return container;
  }
  function passages(doc, parent, terms) {
    const rows = doc.cues.length ? doc.cues : (doc.body || "").split(/\n{2,}/).filter(Boolean).map(t => ({text:t}));
    if (!rows.length) {
      parent.append(text("p", "This save has no readable text yet."));
      return;
    }
    const hits = terms.length ? rows.filter(row => matches(row.text, terms)) : [];
    const list = text("div", null, "passages");
    let index = 0, visible = hits.length ? hits : rows;
    const heading = text("h2", hits.length ? "Matching passages" : doc.cues.length ? "Transcript" : "Saved text");
    const more = button("More passages", append);
    function append() {
      more.remove();
      const end = Math.min(index + 30, visible.length);
      for (; index < end; index++) {
        const row = visible[index];
        const box = text("section", null, "passage");
        const controls = text("div", null, "line");
        const stamp = row.start == null ? "" : clock(row.start);
        controls.append(text("span", stamp, "stamp"), button("Copy quote", () => copy(doc, row), "plain"));
        box.append(controls, mark(row.text, terms));
        list.append(box);
      }
      if (index < visible.length) list.append(more);
    }
    append();
    parent.append(heading, list);
    if (hits.length && hits.length !== rows.length) {
      const all = button("Read all passages", () => {
        all.remove();
        visible = rows;
        index = 0;
        list.replaceChildren();
        heading.textContent = "All passages";
        append();
        heading.scrollIntoView();
      });
      list.after(all);
    }
  }
  async function read(id) {
    const ticket = ++version;
    const kept = remembered() ? await stored("get", id).catch(() => null) : null;
    if (ticket !== version) return;
    let doc;
    try {
      if (!offlineOnly) doc = await request("read", {item_id:id});
      if (doc && kept && ticket === version && remembered()) {
        await stored("put", textCopy(doc)).catch(() =>
          notice("Could not refresh the offline copy. Check your browser storage."));
      }
    } catch (e) {
      if (ticket !== version) return;
      if (e.code === "item_missing") {
        let message = e.message;
        if (kept) {
          try { await stored("delete", id); }
          catch { message = "Clear site data to remove the old offline copy."; }
        }
        if (ticket !== version) return;
        notice(message);
        await search();
        return;
      }
      if (readerRefused(e)) { notice(e.message); return; }
      if (!kept && e.code === "private_only") return;
    }
    if (ticket !== version) return;
    if (!doc) {
      if (!kept) { notice("Wake your computer or open a saved offline copy."); return; }
      doc = kept;
      offlineOnly = true;
      online(false);
    }
    screen("reader");
    const target = $("details");
    const heading = text("h1", doc.title || "Untitled save");
    heading.tabIndex = -1;
    const info = [doc.channel, ...doc.shelves, doc.completeness !== "complete" && doc.completeness].filter(Boolean);
    target.replaceChildren(heading, text("div", info.join(" · "), "meta"));
    const tools = text("div", null, "tools");
    const url = link(doc);
    if (url) {
      const source = text("a", "Open source");
      source.href = url;
      source.target = "_blank";
      source.rel = "noreferrer noopener";
      tools.append(source);
    }
    let present = !!kept;
    const toggle = button(!remembered() ? "Remember this phone" :
      present ? "Remove offline copy" : "Keep text offline", async () => {
      toggle.disabled = true;
      try {
        if (!remembered()) {
          await stored("clear");
          if (ticket !== version || !token) return;
          localStorage.setItem(key, token);
          sessionStorage.removeItem(key);
          toggle.textContent = "Keep text offline";
          tools.querySelector(".small")?.remove();
          notice("Phone remembered. Choose Keep text offline to save this passage.");
          return;
        }
        if (present) {
          await stored("delete", id);
          notice("Offline copy removed.");
        } else {
          if (!await shell || ticket !== version) throw new Error();
          await stored("put", textCopy(doc));
          notice("Text saved in this browser. Forget phone removes it.");
        }
        present = !present;
        toggle.dataset.kept = String(present);
        toggle.textContent = present ? "Remove offline copy" : "Keep text offline";
      } catch {
        notice("This browser could not update offline copies. Check available storage.");
      } finally { toggle.disabled = false; }
    });
    toggle.id = "offlineToggle";
    toggle.dataset.kept = String(present);
    tools.append(toggle);
    if (!remembered()) tools.append(text("p",
      "To keep text offline, remember this phone first. Anyone using this browser can read it.", "small"));
    target.append(tools);
    passages(doc, target, words());
    disclosure("Notes", doc.notes, target);
    disclosure("Pins", doc.pins, target, pin => button(clock(pin.seconds), () => {
      const row = doc.cues.find(c => c.start <= pin.seconds + 1 && c.end >= pin.seconds);
      if (row) { notice(row.text.slice(0, 200)); }
      else notice("No saved passage at this time.");
    }));
    disclosure("Comments", doc.comments, target);
    disclosure("Media", doc.media, target, file => mediaButton(doc, file));
    window.scrollTo(0, 0);
    heading.focus({preventScroll:true});
  }
  $("ask").hidden = /^[A-Za-z0-9_-]{43}$/.test(invitation);
  if ($("ask").hidden || !token) screen("pair");
  else {
    screen("library");
    search();
  }
})();
