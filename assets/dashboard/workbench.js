// Desktop-only tools. Each visit owns its DOM and request lifetime. A reply
// from an earlier visit cannot replace the current item or start another job.
const UoinkStudy = (() => {
  "use strict";
  const id = (name) => document.getElementById(name);
  const dialog = id("study");
  const title = id("studyTitle");
  const content = id("studyContent");
  const status = id("studyStatus");
  const routes = new Map();
  let current;
  let held;
  const text = (value) => String(value ?? "");
  const nice = (value) => text(value).replace(/_/g, " ");
  const num = (value) => typeof value === "number" && Number.isFinite(value) ? value.toLocaleString() : "Unknown";
  const clock = (seconds) => readerClock(seconds);
  const span = (start, end) => clock(start) + " to " + clock(end);
  function el(tag, cls, value) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value != null) node.textContent = text(value);
    return node;
  }
  function group(cls, ...children) {
    const node = el("div", cls);
    node.append(...children.filter((child) => child != null && child !== false));
    return node;
  }
  const row = (...children) => group("study-row", ...children);
  const block = (...children) => group("study-block", ...children);
  const sub = (value) => el("p", "study-sub", value);
  const head = (value) => el("h3", "", value);
  const bold = (value) => el("strong", "", value);
  const paragraph = (value) => el("p", "", value);
  const label = (value, tone = "") => el("span", "study-label " + tone, value);
  function button(name, click, kind = "") {
    const node = el("button", "button " + kind, name);
    node.type = "button";
    node.addEventListener("click", click);
    return node;
  }
  function field(caption, type, key, value = "") {
    const box = el("label", "study-field");
    const tag = type === "textarea" || type === "select" ? type : "input";
    const control = el(tag, "field");
    if (tag === "input") control.type = type;
    control.id = key;
    control.autocomplete = "off";
    control.value = value;
    box.htmlFor = key;
    box.append(el("span", "", caption), control);
    return {box, control};
  }
  function choice(caption, key, entries, selected) {
    const item = field(caption, "select", key);
    for (const [value, name] of entries) item.control.add(new Option(name, value));
    if (selected != null) item.control.value = selected;
    return item;
  }
  function flag(caption, key, checked = false) {
    const box = el("label", "study-flag");
    const control = document.createElement("input");
    control.type = "checkbox";
    control.id = key;
    control.checked = checked;
    box.htmlFor = key;
    box.append(control, el("span", "", caption));
    return {box, control};
  }
  function shelf(key) {
    const options = [...id("topicFilter").options].filter((it) => it.value);
    const item = field("Shelf", "text", key);
    const list = el("datalist");
    list.id = key + "List";
    for (const option of options) list.append(new Option(option.textContent, option.value));
    item.control.setAttribute("list", list.id);
    item.control.placeholder = "All shelves";
    item.control.maxLength = 120;
    item.control.value = state.filters.topic || "";
    item.box.append(list);
    item.params = () => item.control.value.trim() ? {shelf: item.control.value.trim()} : {};
    return item;
  }
  function form(submit, ...children) {
    const node = el("form", "study-form");
    node.append(...children);
    node.addEventListener("submit", (event) => { event.preventDefault(); submit(); });
    return node;
  }
  const primary = (name) => {
    const node = el("button", "button primary", name);
    node.type = "submit";
    return node;
  };
  function stats(entries) {
    const box = el("dl", "study-stats");
    for (const [name, value] of entries) {
      const pair = group("", el("dt", "", name), el("dd", "", typeof value === "number" ? num(value) : value));
      box.append(pair);
    }
    return box;
  }
  function list(host, items, draw, empty, size = 20) {
    const area = group("study-list");
    const nav = group("study-pager");
    let first = 0;
    function paint(focus) {
      const end = Math.min(items.length, first + size);
      area.replaceChildren(...items.slice(first, end).map((it, i) => draw(it, i + first)));
      if (!items.length) area.append(sub(empty || "No matches."));
      nav.replaceChildren();
      if (items.length > size) {
        const prev = button("Previous", () => { first -= size; paint(true); }, "ghost");
        const next = button("Next", () => { first += size; paint(true); });
        prev.disabled = first === 0;
        next.disabled = end === items.length;
        nav.append(prev, sub((first + 1) + "–" + end + " of " + num(items.length)), next);
      }
      if (focus) {
        area.tabIndex = -1;
        area.focus({preventScroll: true});
        area.scrollIntoView({block: "start"});
      }
    }
    paint(false);
    host.replaceChildren(area, nav);
  }
  async function call(group, action, params = {}, signal) {
    return authFetch("/workbench", {method: "POST", body: JSON.stringify({group, action, params}), signal});
  }
  function register(name, context, heading, render) {
    routes.set(name, {context, heading, render});
  }
  function setStatus(note, error) {
    status.textContent = note || "";
    status.hidden = !note;
    status.classList.toggle("study-error", !!error);
  }
  function end(view) {
    if (!view) return;
    view.abort.abort();
    for (const cleanup of view.cleanup) cleanup();
    view.cleanup.length = 0;
  }
  function mount(view) {
    current = view;
    title.textContent = view.heading;
    title.classList.remove("study-item-title");
    title.removeAttribute("title");
    id("studyContext").textContent = view.context;
    setStatus(view.note, view.error);
    content.replaceChildren(view.node);
    if (!dialog.open) dialog.showModal();
    title.focus({preventScroll:true});
    content.scrollTop = view.scroll || 0;
    if (view.returnFocus?.isConnected) view.returnFocus.focus({preventScroll:true});
  }
  function open(name, from = "", origin = document.activeElement) {
    const route = routes.get(name);
    if (!route) { showToast("Reopen Uoink to load this tool."); return; }
    end(held);
    held = null;
    const back = current?.origin || origin;
    end(current);
    const view = {
      name, from, origin: back, context: route.context, heading: route.heading,
      node: group("study-body"), abort: new AbortController(), cleanup: [],
      here() { return current === view && dialog.open; },
      status(message = "", error = false) {
        if (!view.here()) return;
        view.note = message;
        view.error = error;
        setStatus(message, error);
      },
      readerTitle(value) {
        if (!view.here()) return false;
        id("studyContext").textContent = value ? view.heading : view.context;
        title.textContent = value || view.heading;
        title.classList.toggle("study-item-title", !!value);
        if (value) title.title = value;
        else title.removeAttribute("title");
        return title.scrollHeight > title.clientHeight + 1;
      },
      // Show the outcome only when the controls can take keyboard focus again.
      reveal(target, scroll = true) {
        if (!view.here() || !view.node.contains(target)) return;
        if (view.busy) {
          view.outcome = {target, scroll};
          return;
        }
        if (target.tabIndex < 0) target.tabIndex = -1;
        target.focus({preventScroll:true});
        if (scroll) content.scrollTop += target.getBoundingClientRect().top - content.getBoundingClientRect().top - 12;
      },
      async submit(message, worker, cancel) {
        if (!view.here() || view.busy) return;
        const trigger = document.activeElement;
        view.busy = true;
        view.node.inert = true;
        view.node.setAttribute("aria-busy", "true");
        view.status(message);
        if (cancel) {
          const stop = button("Stop", () => {
            stop.disabled = true;
            cancel().catch(() => { if (view.here()) stop.disabled = false; });
          });
          status.append(stop);
        }
        try {
          await worker();
          if (view.here() && view.note === message) view.status("");
        } catch (error) {
          view.status(error.message || "Could not finish. Try again.", true);
        } finally {
          view.busy = false;
          view.node.inert = false;
          view.node.removeAttribute("aria-busy");
          const outcome = view.outcome;
          view.outcome = null;
          if (outcome) view.reveal(outcome.target, outcome.scroll);
          else if (view.here() && view.node.contains(trigger) && !trigger.disabled) {
            trigger.focus({preventScroll:true});
          }
        }
      },
      call(group, action, params) { return call(group, action, params, view.abort.signal); },
    };
    mount(view);
    route.render(view);
  }
  function close(keep = false) {
    const view = current;
    if (!view) return;
    current = null;
    if (keep) {
      view.scroll = content.scrollTop;
      held = view;
    } else end(view);
    dialog.close();
    content.replaceChildren();
    if (view.origin?.isConnected) view.origin.focus({preventScroll:true});
  }
  dialog.addEventListener("cancel", (event) => { event.preventDefault(); close(); });
  id("studyClose").addEventListener("click", () => close());
  document.addEventListener("click", (event) => {
    const link = event.target.closest("[data-study-open]");
    if (!link) return;
    link.closest(".action-menu")?.removeAttribute("open");
    open(link.dataset.studyOpen, link.dataset.studyFrom, link);
  });
  function point(itemId, seconds, caption) {
    if (!itemId || typeof itemId !== "string") return sub("Saved item unavailable.");
    const timed = Number.isFinite(seconds) && seconds >= 0;
    const link = el("a", "study-time", caption || (timed ? "Read at " + clock(seconds) : "Open save"));
    link.href = "#item/" + encodeURIComponent(itemId) + (timed ? "?t=" + seconds : "");
    link.addEventListener("click", (event) => {
      if (event.ctrlKey || event.shiftKey || event.altKey || event.metaKey) return;
      event.preventDefault();
      if (current) {
        current.returnItem = itemId;
        current.returnFocus = link;
      }
      close(true);
      navigateTo(link.hash);
      readerButtons();
    });
    return link;
  }
  function external(url, caption) {
    try {
      const source = new URL(url);
      if (!["https:", "http:"].includes(source.protocol) || source.username || source.password) return null;
      const a = el("a", "study-link", caption || source.hostname);
      a.href = source.href;
      a.rel = "noopener noreferrer";
      a.target = "_blank";
      return a;
    } catch { return null; }
  }
  function copy(caption, value, view) {
    return button(caption, async () => {
      try {
        await navigator.clipboard.writeText(typeof value === "function" ? value() : value);
        view.status("Copied.");
      } catch { view.status("Clipboard access failed. Select the text to copy it.", true); }
    }, "ghost");
  }
  const readerTools = id("studyReaderTools");
  const goBack = button("Back to results", () => {
    if (!held) return;
    const prior = held;
    held = null;
    readerButtons();
    mount(prior);
  });
  readerTools.prepend(goBack);
  function readerButtons(item = state.selectedYoink, side = state.selectedYoinkSidecar || {}, isNote = isNoteContent(item, side)) {
    const itemId = videoIdOf(item);
    goBack.hidden = !held || held.returnItem !== itemId;
    if (!goBack.hidden) goBack.textContent = "Back to " + held.heading.toLowerCase();
    const hasCues = [side.transcript, side.segments].some((parts) => Array.isArray(parts)
      && parts.some((cue) => cue && (cue.start != null || cue.start_seconds != null)));
    const visible = {highlights: side.contact_sheet === "highlights.jpg", sponsors: hasCues && !isNote, script: isNote};
    for (const action of readerTools.querySelectorAll("[data-study-open]")) {
      action.hidden = !itemId || !visible[action.dataset.studyOpen];
    }
    readerTools.hidden = ![...readerTools.querySelectorAll("button")].some((node) => !node.hidden);
  }
  readerTools.showFor = readerButtons;
  readerButtons();

  // The two paste boxes have separate, per-link settings. A late detection or
  // retry cannot borrow an option from the other box.
  for (const node of document.querySelectorAll("[data-video-options]")) {
    const key = node.id;
    const mode = choice("Save", key + "Mode", [
      ["full", "Full video save"], ["light", "Light save"], ["captions", "Captions only"],
    ]);
    const language = flag("Original language only", key + "Original");
    const sheet = flag("Make a highlights sheet", key + "Sheet");
    const help = sub("");
    help.id = key + "Help";
    help.setAttribute("role", "status");
    mode.control.setAttribute("aria-describedby", help.id);
    node.append(row(mode.box, language.box, sheet.box), help);
    let source = "";
    function update() {
      const full = mode.control.value === "full";
      sheet.box.hidden = !full;
      if (!full) sheet.control.checked = false;
      const note = {
        full: "Includes screenshots and a transcript when available.",
        light: "Saves words and up to 20 top comments when available. Local transcription may use audio.",
        captions: "No video, audio or local transcription. If captions are unavailable, the save stops.",
      }[mode.control.value];
      const original = !language.control.checked ? "" : " Skips translations and stops if the language is unclear."
        + (full ? " Retained video will be silent." : "");
      help.textContent = note + original + (sheet.control.checked ? " The sheet includes the opening, replay peaks and chapter starts when available." : "");
    }
    node.addEventListener("change", update);
    node.showFor = (detected) => {
      const supported = detected?.ok && detected.endpoint === "/extract" && (detected.source === "youtube_video"
        || (detected.source === "short_video" && detected.platform === "youtube"));
      const next = supported ? detected.canonical : "";
      if (next !== source) {
        source = next;
        mode.control.value = "full";
        sheet.control.checked = language.control.checked = false;
        update();
      }
      node.hidden = !source;
    };
    node.selection = () => {
      if (!source) return {};
      const result = {};
      if (mode.control.value !== "full") result.detail = mode.control.value;
      if (language.control.checked) result.original_language = true;
      if (sheet.control.checked && mode.control.value === "full") result.highlights = true;
      return result;
    };
  }

  register("doctor", "This computer", "Setup checks", (view) => {
    const result = group("");
    const again = button("Run again", run);
    view.node.append(row(sub("Checks this app’s access. A scheduled task can have different permissions."), again), result);
    function run() {
      view.submit("Checking this computer…", async () => {
        let report;
        try { report = await view.call("system", "doctor"); }
        catch (e) {
          if (e.data?.code !== "doctor_failed" || !Array.isArray(e.data.checks)) throw e;
          report = e.data;
        }
        const summary = {ok:0, warning:0, error:0, unknown:0, skipped:0};
        for (const check of report.checks) summary[check.status]++;
        const key = {ok:"Passed", warning:"Check", error:"Failed", unknown:"Unknown", skipped:"Skipped"};
        const rank = {error:0, warning:1, unknown:2, skipped:3, ok:4};
        const values = [...report.checks].sort((a,b) => rank[a.status] - rank[b.status]);
        const body = group("");
        result.replaceChildren(stats([["Passed",summary.ok], ["Warnings",summary.warning],
          ["Failed",summary.error], ["Unknown",summary.unknown], ["Skipped",summary.skipped]]),
          sub((report.version ? "Uoink " + report.version : "Version unavailable") + " · " + report.platform + (report.isolated ? " · Isolated profile" : "")), body);
        list(body, values, (check) => {
          const entry = block(row(label(key[check.status],check.status),bold(check.label)), paragraph(check.message));
          if (check.fix && check.status !== "ok" && check.status !== "skipped") entry.append(sub(check.fix));
          return entry;
        }, "No checks returned.", 50);
        view.status(summary.error ? "Some checks failed. See the suggested fixes below." : "Checks complete.", !!summary.error);
      });
    }
    run();
  });

  register("highlights", "Reader", "Video highlights", (view) => {
    const item = state.selectedYoink;
    const side = state.selectedYoinkSidecar || {};
    view.submit("Opening the saved sheet…", async () => {
      const path = joinLocalPath(folderPathOf(item), "highlights.jpg");
      if (!path || side.contact_sheet !== "highlights.jpg") throw new Error("The saved sheet is unavailable.");
      const token = await getToken();
      const response = await fetch("/file?path=" + encodeURIComponent(path), {
        signal:view.abort.signal, headers:{"X-Uoink-Token":token},
      });
      if (!response.ok) throw new Error("Could not read highlights.jpg in the saved folder.");
      const blob = await response.blob();
      if (!view.here()) return;
      const url = URL.createObjectURL(blob);
      view.cleanup.push(() => URL.revokeObjectURL(url));
      const image = el("img", "study-sheet");
      image.alt = "Saved highlights for " + (item.title || "this video");
      image.src = url;
      const save = el("a", "study-link", "Save image");
      save.href = url;
      save.download = "highlights.jpg";
      const times = group("study-times");
      for (const frame of side.highlight_frames || []) {
        const name = {replay:"Replay peak", opening:"Opening", chapter:"Chapter"}[frame.reason];
        times.append(point(videoIdOf(item), frame.seconds, clock(frame.seconds) + " · " + name));
      }
      view.node.append(row(bold(item.title), save), image, sub("Choose a time to open the passage in Reader."), times);
    });
  });

  return Object.freeze({el, group, row, sub, head, paragraph, bold, label, button, field, choice, flag,
    shelf, form, primary, stats, list, point, external, copy, register, open, close, call,
    block, nice, clock, span, num, id});
})();
