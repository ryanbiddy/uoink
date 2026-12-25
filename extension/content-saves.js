// Read only the rendered saves list. Scrolling and helper requests need a click.
(() => {
  "use strict";

  function pageUrl(value, base, hosts) {
    if (typeof value !== "string" || !value || /[\s\\]/.test(value)) return null;
    try {
      const url = new URL(value, base);
      return url.protocol === "https:" && !url.port && !url.username && !url.password
        && hosts.includes(url.hostname) ? url : null;
    } catch {
      return null;
    }
  }

  function parseYouTubeId(value) {
    const url = pageUrl(value, "https://www.youtube.com", ["www.youtube.com", "m.youtube.com", "youtube.com"]);
    if (!url || url.pathname !== "/watch") return null;
    const id = url.searchParams.get("v");
    return id && id.length === 11 && /^[A-Za-z0-9_-]{11}$/.test(id) ? id : null;
  }

  function normalizeXStatus(value) {
    const url = pageUrl(value, "https://x.com", ["x.com", "twitter.com", "www.x.com", "www.twitter.com"]);
    // Media, analytics and other action links are not the tweet's permalink.
    const match = url && url.pathname.match(/^\/([A-Za-z0-9_]{1,15})\/status\/([0-9]+)\/?$/);
    return match ? `https://x.com/${match[1]}/status/${match[2]}` : null;
  }

  function normalizeRedditPermalink(value) {
    const url = pageUrl(value, "https://www.reddit.com", ["reddit.com", "www.reddit.com", "old.reddit.com"]);
    const match = url && url.pathname.match(/^\/r\/([A-Za-z0-9_]+)\/comments\/([A-Za-z0-9]+)\/([^/\s?#]+)(?:\/([A-Za-z0-9]+))?\/?$/);
    if (!match || match[3] === "." || match[3] === "..") return null;
    return `https://www.reddit.com/r/${match[1]}/comments/${match[2]}/${match[3]}/`
      + (match[4] ? `${match[4]}/` : "");
  }

  // A bookmark folder's name, as the page header shows it. Bookmarks itself
  // is not a folder. The helper uses it as the shelf for these saves.
  function cleanFolderName(value) {
    if (typeof value !== "string") return null;
    const text = value.replace(/\s+/g, " ").trim();
    return text && text.length <= 64 && !/[\u0000-\u001f\u007f]/.test(text) && /[\p{L}\p{N}]/u.test(text)
      && text.toLowerCase() !== "bookmarks" ? text : null;
  }

  // Fail safe: exactly one header name, and not the page's generic title in
  // the reader's language (the Bookmarks link's own label). Anything else
  // means no folder, so the saves get no hint rather than a wrong one.
  function folderNameFrom(headings, genericLabel) {
    const names = [...new Set((headings || []).map(cleanFolderName).filter(Boolean))];
    if (names.length !== 1) return null;
    const generic = typeof genericLabel === "string" ? genericLabel.replace(/\s+/g, " ").trim().toLowerCase() : "";
    return generic && names[0].toLowerCase() === generic ? null : names[0];
  }

  // Tests can exercise parsing without a DOM, extension APIs, or networking.
  if (globalThis.__UOINK_SAVES_TEST__ === true) {
    globalThis.__UOINK_SAVES_HELPERS__ = {
      parseYouTubeId, normalizeXStatus, normalizeRedditPermalink, cleanFolderName, folderNameFrom,
    };
    return;
  }

  // Headings in the column's top bar, never one inside a post or article.
  function folderHeadingTexts() {
    const nodes = Array.from(document.querySelectorAll('[data-testid="primaryColumn"] h2[role="heading"]') || []);
    return nodes.filter((node) => !(node.closest && node.closest('article, [data-testid="tweet"]')))
      .map((node) => node.textContent || "");
  }

  function bookmarksLabel() {
    const link = document.querySelector('a[href="/i/bookmarks"]');
    if (!link) return "";
    return (link.getAttribute && link.getAttribute("aria-label")) || link.textContent || "";
  }

  // On a Reddit saves page only these containers are saves. Links written
  // inside someone's text, or that a saved post points at, are not.
  const REDDIT_POST = "shreddit-post[permalink], .thing[data-permalink]";
  const REDDIT_TEXT = '.md, .usertext-body, [slot="text-body"]';
  function savedPostId(node) {
    let post = null;
    // The outermost container is the save; a crosspost preview can sit inside it.
    for (let at = node.closest?.(REDDIT_POST); at; at = at.parentElement?.closest(REDDIT_POST)) post = at;
    // A post on someone's profile has a /user/ permalink, so read only the id.
    const link = post && (post.getAttribute("permalink") || post.getAttribute("data-permalink"));
    return link && link.match(/(?:\/(?:r|user|u)\/[^/]+)?\/comments\/([A-Za-z0-9]+)/)?.[1].toLowerCase();
  }
  const MAX_ITEMS = 5000;
  const COLLECT_MS = 500;
  const SCROLL_MS = 2500;
  const PREFIX = "uoink-saves-";
  const items = new Map();
  let active = null;
  let closedKey = null;
  let host = null;
  let panel = null;
  let controls = null;
  let observer = null;
  let collectTimer = null;
  let lastCollect = 0;
  let scrollTimer = null;
  let lastScrollY = window.scrollY;
  let lastCount = 0;
  let emptySteps = 0;
  let busy = false;
  let batch = null;
  let stagedSize = 0;

  function detectPage() {
    const { hostname, pathname, search, protocol } = window.location;
    if (protocol !== "https:") return null;
    if (hostname === "www.youtube.com" && /^\/playlist\/?$/.test(pathname)
        && new URLSearchParams(search).get("list") === "WL") {
      return { source: "watch_later", label: "Watch Later videos", key: "watch_later" };
    }
    const bookmarks = ["x.com", "twitter.com"].includes(hostname)
      && pathname.match(/^\/i\/bookmarks(?:\/([0-9]{1,25}))?\/?$/);
    if (bookmarks) {
      return { source: "x_bookmarks", label: "bookmarks", folderPage: !!bookmarks[1],
        key: bookmarks[1] ? `x_bookmarks:${bookmarks[1]}` : "x_bookmarks" };
    }
    if (["www.reddit.com", "old.reddit.com"].includes(hostname)
        && /^\/user\/[A-Za-z0-9_-]+\/saved\/?$/i.test(pathname)) {
      return { source: "reddit_saved", label: "saved posts", key: pathname.replace(/\/$/, "") };
    }
    return null;
  }

  function setText(node, text) {
    // Do not feed our own updates back into the page observer.
    if (node.textContent !== text) node.textContent = text;
  }

  function render() {
    if (!controls) return;
    setText(controls.heading, `Uoink: ${items.size} ${active.label} found`);
    setText(controls.scroll, scrollTimer === null ? "Auto-scroll" : "Stop");
    setText(controls.send, batch && !batch.succeeded ? "Retry" : `Send ${items.size} to Uoink`);
    setText(controls.scrolling, scrollTimer !== null ? `Scrolling... ${items.size} found`
      : items.size === MAX_ITEMS ? "5,000-item limit reached." : "");
    controls.scroll.disabled = busy || items.size >= MAX_ITEMS;
    controls.send.disabled = !!(busy || !items.size || (batch && batch.succeeded
      && (batch.nextOffset !== null || items.size <= stagedSize)));
    controls.next.hidden = !batch || !batch.succeeded || batch.nextOffset === null;
    controls.next.disabled = busy;
    panel.setAttribute("aria-busy", String(busy));
    setText(controls.progress, batch ? `${batch.done} of ${batch.total} sent` : "");
  }

  function remember(id, value) {
    if (!id || !value || value.length > 300 || items.has(id) || items.size >= MAX_ITEMS) return;
    items.set(id, value);
  }

  function collect() {
    if (collectTimer !== null) clearTimeout(collectTimer);
    collectTimer = null;
    if (document.hidden) return;
    const previous = active;
    syncPage();
    if (!active || active !== previous || items.size >= MAX_ITEMS) return;
    lastCollect = Date.now();
    if (active.source === "watch_later") {
      for (const row of document.querySelectorAll("ytd-playlist-video-renderer")) {
        for (const link of row.querySelectorAll('a#video-title, a[href*="watch?v="]')) {
          const id = parseYouTubeId(link.getAttribute("href"));
          if (!id) continue;
          remember(id, id);
          break;
        }
        if (items.size >= MAX_ITEMS) break;
      }
    } else if (active.source === "x_bookmarks") {
      for (const tweet of document.querySelectorAll('article[data-testid="tweet"]')) {
        for (const time of tweet.querySelectorAll("time")) {
          if (time.closest('article[data-testid="tweet"]') !== tweet) continue;
          const link = time.closest("a[href]");
          const url = link && normalizeXStatus(link.getAttribute("href"));
          if (url) {
            remember(url.split("/").pop(), url);
            break;
          }
        }
        if (items.size >= MAX_ITEMS) break;
      }
    } else {
      const feed = document.querySelector("main") || document.querySelector("#siteTable")
        || document.querySelector("shreddit-feed") || document;
      for (const row of feed.querySelectorAll(`${REDDIT_POST}, a[href*="/comments/"]`)) {
        if (row.closest?.(REDDIT_TEXT)) continue;
        const url = normalizeRedditPermalink(row.getAttribute("permalink")
          || row.getAttribute("data-permalink") || row.getAttribute("href"));
        if (url) {
          const parts = new URL(url).pathname.split("/");
          const saved = savedPostId(row);
          if (saved && saved !== parts[4].toLowerCase()) continue;
          remember(`${parts[4].toLowerCase()}:${(parts[6] || "").toLowerCase()}`, url);
        }
        if (items.size >= MAX_ITEMS) break;
      }
    }
    if (items.size >= MAX_ITEMS) stopScrolling();
    render();
  }

  function scheduleCollect(records) {
    if (document.hidden || !active || collectTimer !== null || items.size >= MAX_ITEMS) return;
    if (records.every((record) => panel.contains(record.target))) return;
    collectTimer = setTimeout(collect, Math.max(0, COLLECT_MS - (Date.now() - lastCollect)));
  }

  function stopScrolling() {
    if (scrollTimer !== null) clearInterval(scrollTimer);
    scrollTimer = null;
    render();
  }

  function scrollStep() {
    window.scrollBy({ top: Math.round(window.innerHeight * 0.9), behavior: "instant" });
    lastScrollY = window.scrollY;
  }

  function toggleScrolling() {
    if (scrollTimer !== null) { stopScrolling(); return; }
    const page = active;
    collect();
    if (!active || active !== page || busy || items.size >= MAX_ITEMS) return;
    lastCount = items.size;
    emptySteps = 0;
    lastScrollY = window.scrollY;
    scrollTimer = setInterval(() => {
      syncPage();
      if (!active || scrollTimer === null) return;
      emptySteps = items.size === lastCount ? emptySteps + 1 : 0;
      lastCount = items.size;
      if (emptySteps >= 4 || items.size >= MAX_ITEMS) { stopScrolling(); return; }
      scrollStep();
    }, SCROLL_MS);
    scrollStep();
    render();
  }

  function sendMessage(message) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage(message, (response) => {
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message));
        } else if (!response) {
          reject(new Error("Uoink didn't respond. Reload this page and try again."));
        } else {
          resolve(response);
        }
      });
    });
  }

  async function send(next) {
    const previous = active;
    syncPage();
    if (!active || active !== previous || busy) return;
    stopScrolling();
    if (!next) collect();
    if (next ? !batch || !batch.succeeded || batch.nextOffset === null : !items.size) return;
    const retry = !next && batch && !batch.succeeded;
    const page = active;
    const offset = next ? batch.nextOffset : 0;
    const size = items.size;
    const folder = page.folderPage ? folderNameFrom(folderHeadingTexts(), bookmarksLabel()) : null;
    const message = next || retry ? { type: "stcImportNext", url: batch.url, offset }
      : { type: "stcStageSaves", source: page.source,
        items: Array.from(items.values()).slice(0, MAX_ITEMS), ...(folder ? { folder } : {}) };
    busy = true;
    setText(controls.status, "Sending to Uoink...");
    render();
    try {
      const result = await sendMessage(message);
      syncPage();
      if (active !== page) return;
      if (!next && !retry && /^uoink-saves:[0-9a-f]{16}$/.test(result.url)) {
        stagedSize = size;
        batch = { url: result.url, total: Number(result.total ?? result.count) || 0,
          done: 0, nextOffset: null, succeeded: false };
      }
      if (!result.ok) throw new Error(result.error || "Uoink couldn't import these saves.");
      if (batch) {
        batch.total = Number(result.total) || 0;
        batch.done = Math.min(batch.total, offset + (Number(result.found) || 0));
        batch.nextOffset = Number.isSafeInteger(result.next_offset) && result.next_offset >= 0
          ? result.next_offset : null;
        batch.succeeded = true;
      }
      setText(controls.status, result.message || "Sent to Uoink.");
    } catch (error) {
      syncPage();
      if (active === page) setText(controls.status, error.message || String(error));
    } finally {
      if (active === page) { busy = false; render(); }
    }
  }

  function element(tag, name, text) {
    const node = document.createElement(tag);
    node.className = PREFIX + name;
    if (text) node.textContent = text;
    return node;
  }

  function button(name, text, action) {
    const node = element("button", name, text);
    node.type = "button";
    node.addEventListener("click", (event) => {
      // A page script calling .click() must not start a collection or import.
      if (!event.isTrusted || node.disabled) return;
      event.stopPropagation();
      action();
    });
    return node;
  }

  function createPanel() {
    host = document.createElement("div");
    host.id = "uoink-saves-host";
    host.style.cssText = "all: initial !important; position: fixed !important; right: 20px !important; "
      + "bottom: 20px !important; z-index: 2147483647 !important;";
    const shadow = host.attachShadow({ mode: "closed" });
    const style = document.createElement("style");
    style.textContent = `
      #uoink-saves-panel { all: initial; display: block; position: relative;
        box-sizing: border-box; width: 320px; max-width: calc(100vw - 40px);
        padding: 16px; border: 1px solid #EBD5C5; border-radius: 12px; background: #FFFFFF;
        color: #0A0A0A; font: 13px/1.5 system-ui, sans-serif; box-shadow: 0 4px 14px #0004; }
      #uoink-saves-panel * { box-sizing: border-box; }
      #uoink-saves-panel .uoink-saves-heading { display: block; padding-right: 32px; font-weight: 600; }
      #uoink-saves-panel .uoink-saves-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
      #uoink-saves-panel button { all: unset; box-sizing: border-box; display: inline-flex;
        align-items: center; justify-content: center; min-height: 36px; padding: 0 12px;
        border: 1px solid #94745F; border-radius: 18px; background: #FFFFFF; color: #0A0A0A;
        font: 600 13px/1.5 system-ui, sans-serif; cursor: pointer; touch-action: manipulation; }
      #uoink-saves-panel button:hover { background: #FBE6D6; }
      #uoink-saves-panel .uoink-saves-send, #uoink-saves-panel .uoink-saves-next {
        background: #C2410C; color: #FFFFFF; border-color: #C2410C; }
      #uoink-saves-panel .uoink-saves-send:hover, #uoink-saves-panel .uoink-saves-next:hover { background: #B23C0B; }
      #uoink-saves-panel button:focus-visible { outline: 2px solid #0A0A0A; outline-offset: 2px; }
      #uoink-saves-panel button:disabled { opacity: 0.55; cursor: default; }
      #uoink-saves-panel .uoink-saves-close { position: absolute; right: 8px; top: 8px;
        min-height: 32px; width: 32px; padding: 0; border: 0; font-size: 20px; }
      #uoink-saves-panel .uoink-saves-status, #uoink-saves-panel .uoink-saves-progress,
      #uoink-saves-panel .uoink-saves-scrolling { display: block; margin-top: 8px; overflow-wrap: anywhere; }
      #uoink-saves-panel [hidden], #uoink-saves-panel :empty { display: none; }
    `;
    shadow.appendChild(style);
    panel = element("section", "panel");
    panel.id = PREFIX + "panel";
    panel.setAttribute("aria-label", "Uoink saves");
    const heading = element("div", "heading");
    const scrolling = element("div", "scrolling");
    scrolling.setAttribute("role", "status");
    const status = element("div", "status");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    const progress = element("div", "progress");
    const actions = element("div", "actions");
    const close = button("close", "×", () => { closedKey = active.key; deactivate(); });
    close.setAttribute("aria-label", "Close Uoink saves panel");
    const scroll = button("scroll", "Auto-scroll", toggleScrolling);
    const sendButton = button("send", "", () => send(false));
    const next = button("next", "Next 50", () => send(true));
    for (const node of [scroll, sendButton, next]) actions.appendChild(node);
    for (const node of [heading, close, scrolling, actions, status, progress]) panel.appendChild(node);
    controls = { heading, scrolling, status, progress, close, scroll, send: sendButton, next };
    shadow.appendChild(panel);
    (document.documentElement || document.body).appendChild(host);
    render();
  }

  function deactivate() {
    if (observer) observer.disconnect();
    observer = null;
    if (collectTimer !== null) clearTimeout(collectTimer);
    collectTimer = null;
    stopScrolling();
    if (host) host.remove();
    host = panel = controls = active = batch = null;
    busy = false;
    stagedSize = 0;
    items.clear();
  }

  function syncPage() {
    const page = detectPage();
    if (closedKey !== (page && page.key)) closedKey = null;
    if (page && page.key === closedKey) return;
    if (page && active && page.key === active.key) return;
    if (!page && !active) return;
    deactivate();
    if (!page) return;
    active = page;
    createPanel();
    collect();
    observer = new MutationObserver(scheduleCollect);
    observer.observe(document.body, { childList: true, subtree: true, characterData: false,
      attributes: true, attributeFilter: ["href", "permalink", "data-permalink"] });
  }

  document.addEventListener("yt-navigate-finish", syncPage);
  window.addEventListener("popstate", syncPage);
  if (globalThis.navigation) globalThis.navigation.addEventListener("navigatesuccess", syncPage);
  // Content scripts cannot reliably patch the page's isolated History API.
  setInterval(() => { if (!document.hidden) syncPage(); }, 1000);
  window.addEventListener("scroll", () => {
    if (scrollTimer !== null && window.scrollY < lastScrollY - 1) stopScrolling();
    lastScrollY = window.scrollY;
  }, { passive: true });
  window.addEventListener("wheel", (event) => {
    if (event.isTrusted && event.deltaY < 0) stopScrolling();
  }, { passive: true });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stopScrolling();
    else { syncPage(); collect(); }
  });
  syncPage();
})();
