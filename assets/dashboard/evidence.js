// These checks read only saved sources. The previewed repair is the one
// operation in this file that can put a capture back on the network queue.
((ui) => {
  "use strict";
  const {el, group, row, block, sub, head, paragraph, bold, label, button, field, choice, flag,
    shelf, form, primary, stats, list, point, external, copy, register, nice, clock, span, num} = ui;
  const statusName = {
    unchecked: "Not checked", ready: "Timed text", represented: "In the source list", omitted: "Missing from the list",
    unused: "Read but uncited", unchosen: "Outside the selection", no_timed_text: "No timed text",
    queued: "Queued", waiting: "Waiting", failed: "Failed",
    exact: "Wording matches", approximate: "Possible match", ambiguous: "Multiple matches",
    missing: "No match", redacted: "Private line skipped", private: "Private line skipped",
  };
  const flags = {
    incomplete_scan: "Partial search", uncited: "No citation", unsupported: "No exact support", verify_claim: "Check the claim",
    wrong_source: "Check the source", wrong_time: "Check the time", redacted: "Private line skipped",
    approximate_limited: "More possible matches", check_numbers_or_negation: "Check numbers and negations",
  };
  const tone = (key) => ["represented","ready","exact"].includes(key) ? "ok"
    : ["failed","wrong_source","wrong_time","missing"].includes(key) ? "error" : "warning";
  function sourceLine(item) {
    const source = item.title || item.item_id;
    return [item.text, [source, clock(item.start), item.deep_link || item.context_url].filter(Boolean).join(" · ")].join("\n");
  }
  function match(view, item) {
    const link = item.deep_link && external(item.deep_link, "Open source");
    const source = {asr:"Local transcription",local_asr:"Local transcription",captions:"Saved captions",
      auto_captions:"Automatic captions",manual_captions:"Uploaded captions"}[item.transcript_source];
    const notes = [source, item.selection === "sample" ? "Sample passage" :
      item.selection === "question_terms" ? "Shares words with the question" : ""].filter(Boolean);
    const card = group("study-passage", row(point(item.item_id, item.start), bold(item.title || item.item_id)),
      el("blockquote", "", item.text));
    if (notes.length) card.append(sub(notes.join(" · ")));
    const buttons = row(copy("Copy with source", () => sourceLine(item), view), link);
    if (typeof item.context === "string" && item.context !== item.text && item.context.trim()) {
      const details = el("details", "study-disclosure");
      details.append(el("summary", "", "Surrounding lines"), paragraph(item.context));
      card.append(details);
    }
    card.append(buttons);
    return card;
  }

  function reviewScript(view, data) {
    const counts = data.counts || {};
    const skipped = Object.values(data.skipped || {}).reduce((n, value) => n + Number(value), 0);
    const display = group("");
    const totals = ["exact", "approximate", "ambiguous", "missing", "redacted"].filter(key => counts[key])
      .map(key => [statusName[key], counts[key]]);
    const results = group("study-result", sub(num(data.checked_sources) +
      (data.checked_sources === 1 ? " source checked" : " sources checked") + (skipped ? " · " + num(skipped) + " skipped" : "") +
      ". A match confirms saved wording. Read the passage to decide whether it supports the claim."));
    if (data.partial) results.prepend(label("Scan limit reached. Try a smaller shelf.", "warning"));
    if (totals.length > 1 || data.checks.length > 1) results.prepend(stats(totals));
    const problem = (check) => check.status !== "exact" || check.flags.length > 0;
    const filter = flag("Only show lines to review", "scriptNeedsWork");
    const refresh = () => {
      const items = filter.control.checked ? data.checks.filter(problem) : data.checks;
      list(display, items, (check) => {
        const isPrivate = check.flags.includes("redacted");
        const status = isPrivate ? "redacted" : check.status;
        const note = check.kind === "quote" ? "Quotation" : "Claim";
        const piece = block(row(label("Line " + check.line + " · " + note),
          label(statusName[status] || nice(status), tone(status))),
          paragraph(isPrivate ? "This line looks private. Uoink skipped it." : check.text));
        const detail = check.flags.filter((item) => item !== "redacted" && !isPrivate);
        if (detail.length) piece.append(row(...detail.map((key) => label(flags[key] || nice(key), tone(key)))));
        if (check.cited_start != null && check.flags.includes("wrong_time")) {
          const times = check.cited_times.map(it => (it.kind === "link" ? "Playback link " : "Draft time ") +
            (it.end == null || it.end === it.start ? clock(it.start) : span(it.start, it.end)));
          piece.append(sub(times.join(" · ") + ". Compare with the saved passage below."));
        }
        for (const item of check.matches) piece.append(match(view, item));
        return piece;
      }, filter.control.checked ? "No lines need attention under this filter." : "No quotations or claims found. Add some script text.", 12);
    };
    filter.control.addEventListener("change", refresh);
    if (skipped) {
      const why = {no_timed_text:"with no timed text", held:"awaiting transcript review", scan_limit:"at the scan limit"};
      for (const [key,count] of Object.entries(data.skipped)) {
        if (!count) continue;
        const reason = why[key] || "(" + nice(key) + ")";
        results.append(sub("Skipped " + num(count) + (count === 1 ? " source " : " sources ") + reason + "."));
      }
    }
    if (data.checks.length > 1) results.append(filter.box);
    results.append(display);
    refresh();
    return results;
  }
  register("script", "Saved transcripts", "Check a script", (view) => {
    const box = field("Your draft", "textarea", "scriptText",
      view.from === "writing" ? (els.writingOutput.dataset.rawText || currentWritingText()) : "");
    box.control.required = true;
    box.control.maxLength = 100000;
    box.control.rows = 6;
    box.control.placeholder = "Paste a script, including quotes, source links and timestamps.";
    const scope = shelf("scriptShelf");
    const videos = flag("Videos only", "scriptVideos");
    const result = group("");
    const input = form(() => view.submit("Checking saved transcripts…", async () => {
      const data = await view.call("review", "check", {text:box.control.value, ...scope.params(), videos_only:videos.control.checked});
      if (!view.here()) return;
      result.replaceChildren(reviewScript(view, data));
      view.status(data.partial ? "Some sources were not checked." : "Checked " + data.checks.length + (data.checks.length === 1 ? " passage." : " passages."), !!data.partial);
      view.reveal(result);
    }), box.box, row(scope.box, videos.box, primary("Check wording")));
    input.addEventListener("input", () => { result.replaceChildren(); view.status(""); });
    view.node.append(sub("Checks a copy on this computer. Your draft stays unchanged."), input, result);
    if (view.from === "note") {
      const item_id = videoIdOf(state.selectedYoink);
      view.submit("Reading the note…", async () => {
        const note = await view.call("review", "note", {item_id});
        box.control.value = note.text;
      });
    }
  });

  // JSON.parse keeps only the last duplicate key. Check the raw object keys
  // first, including escaped spellings, then let the native parser check syntax.
  function coverageRecord(value) {
    const stack = [];
    for (let i = 0; i < value.length; i++) {
      const c = value[i];
      if (c === "{" || c === "[") {
        if (stack.length >= 64) throw new Error();
        stack.push(c === "{" ? new Set() : null);
      } else if (c === "}" || c === "]") {
        stack.pop();
      } else if (c === '"') {
        const start = i++;
        while (i < value.length && value[i] !== '"') {
          if (value[i] === "\\") i++;
          i++;
        }
        let next = i + 1;
        while (next < value.length && /[ \n\t\r]/.test(value[next])) next++;
        if (value[next] === ":") {
          const names = stack.at(-1);
          const name = JSON.parse(value.slice(start, i + 1));
          if (!names || names.has(name)) throw new Error();
          names.add(name);
        }
      }
    }
    return JSON.parse(value);
  }

  function coverageIds(text) {
    const ids = text.split(/[,\s]+/).filter(Boolean);
    if (text.length > 512000 || ids.length > 10000 || ids.some(key => !/^[A-Za-z0-9_-][A-Za-z0-9_.:-]{0,191}$/.test(key))) {
      throw new Error("Choose up to 10,000 saved IDs separated by spaces, commas or new lines.");
    }
    return ids.join("\n");
  }

  // Discard the file after reading its IDs. Never request any path or link in it.
  async function readIds(file) {
    if (!file || file.size > 8 * 1024 * 1024) throw new Error("Choose an export index or ID file up to 8 MB. Use the CLI for larger files.");
    let value;
    try { value = new TextDecoder("utf-8", {fatal:true}).decode(await file.arrayBuffer()); }
    catch { throw new Error("Choose a readable UTF-8 file."); }
    if (!/\.jsonl?$/i.test(file.name)) return coverageIds(value);
    const keys = new Set();
    try {
      const index = /\.json$/i.test(file.name);
      const data = index ? coverageRecord(value) : null;
      if (index && (data?.complete !== true || !["pack","flat"].includes(data.format) || data.version !== 1 || !Array.isArray(data.items))) throw new Error();
      const rows = index ? data.items : value.matchAll(/[^\r\n]+/g);
      for (const entry of rows) {
        if (!index && !entry[0].trim()) continue;
        const line = index ? entry : coverageRecord(entry[0]);
        const key = Object.hasOwn(line, "item_id") ? line.item_id : line.video_id;
        if (typeof key !== "string" || !/^[A-Za-z0-9_-][A-Za-z0-9_.:-]{0,191}$/.test(key)
            || (Object.hasOwn(line, "video_id") && line.video_id !== key)) throw new Error();
        if (index && line.status === "skipped") continue;
        if (index && line.status !== "exported") throw new Error();
        keys.add(key);
        if (keys.size > 10000) throw new Error();
      }
    } catch {
      throw new Error("Choose a finished Uoink index or JSONL with an item_id or video_id on every line. Use up to 10,000 different IDs.");
    }
    return coverageIds([...keys].join("\n"));
  }

  function reviewCoverage(view, data, basis, receipt = null) {
    const counts = data.counts;
    const summary = {library:"Readiness", digest:"Compared with your list", report:"Citations in the report", excerpts:"Excerpts used so far"};
    const essentials = [["Saves", data.total], ["Timed", counts.timed]];
    if (data.basis !== "library") {
      essentials.push([data.basis === "report" ? "Cited" : "In list",counts.represented],
        ["Omitted",counts.omitted]);
    }
    const totals = stats(essentials);
    if (essentials.length === 4) totals.classList.add("study-compact");
    const result = group("study-result", head(summary[data.basis]), totals);
    if (receipt) result.prepend(receipt);
    const extras = [[counts.no_timed_text,"without timed text"], [counts.queued,"queued"],
      [counts.waiting,"waiting"], [counts.failed,"failed"]].filter(([count]) => count);
    if (extras.length) result.append(sub(extras.map(([n,what]) => num(n) + " " + what).join(" · ")));
    if (data.partial) result.append(label(num(counts.unchecked) + " unchecked. Choose a smaller shelf to finish the scan.","warning"));
    if (data.pacer?.waiting) {
      const until = new Date(data.pacer.next_allowed_at * 1000);
      const why = {bot_check:"bot check", rate_limited:"rate limit", after_bot_check:"cooldown after a bot check", pace:"request spacing"};
      result.append(sub("YouTube paused until " + until.toLocaleString() + " · " + (why[data.pacer.reason] || "scheduled pause")));
    }
    if (data.outside) result.append(sub(num(data.outside) + " source IDs fall outside this selection."));
    if (data.basis === "report" || data.basis === "excerpts") {
      result.append(sub("A shortlist alone does not count as evidence. Unselected items stay separate from omissions."));
    }
    const statuses = ["omitted","unused","failed","unchecked","waiting","no_timed_text","unchosen","queued","ready","represented"];
    const items = data.items.concat(data.queue).sort((a,b) => statuses.indexOf(a.status) - statuses.indexOf(b.status));
    const filter = choice("Show", "coverageFilter", [["all","All saves and jobs"],
      ...statuses.filter((k) => items.some(it => it.status === k)).map((k) => [k, statusName[k]])]);
    const preview = button("Preview selection", plan, "primary");
    const selected = new Set();
    const tally = sub("");
    const body = group("study-eligible");
    const output = group("study-result");
    const resultContainer = result;
    const controls = row(tally, preview);
    controls.classList.add("study-choices");
    tally.setAttribute("role","status");
    result.append(output, filter.box, controls, body);
    function update() {
      controls.hidden = !selected.size;
      preview.disabled = !selected.size;
      tally.textContent = num(selected.size) + " selected";
      output.replaceChildren();
    }
    function render() {
      const rows = filter.control.value === "all" ? items : items.filter((it) => it.status === filter.control.value);
      list(body, rows, (it, i) => {
        const source = it.title || it.item_id || "Queue item " + it.pending_id;
        const title = group("study-item-info", bold(source));
        const extra = it.reason === it.status ? "" : nice(it.reason);
        const tags = (it.shelves || []).filter(Boolean);
        const detail = [it.pending_id && it.item_id ? "Queue item " + it.pending_id : "", ...tags, extra].filter(Boolean).join(" · ");
        if (detail) title.append(sub(detail));
        const actions = row();
        if (!it.pending_id && it.item_id) actions.append(point(it.item_id));
        const box = group("study-source-row", title, label(statusName[it.status] || nice(it.status), tone(it.status)));
        if (it.action === "evidence" || it.action === "retry") {
          const select = flag(it.action === "retry" ? "Retry save" : "Get passage", "coveragePick" + i, selected.has(it));
          select.control.setAttribute("aria-label", select.box.textContent + " for " + source);
          select.control.addEventListener("change", () => {
            if (select.control.checked && selected.size === 100) {
              select.control.checked = false;
              view.status("Review up to 100 items at once.", true);
              return;
            }
            if (select.control.checked) selected.add(it);
            else selected.delete(it);
            update();
            view.status("");
          });
          actions.prepend(select.box);
        }
        if (actions.childElementCount) box.append(actions);
        return box;
      }, "No saves or jobs in this selection.");
    }
    function plan() {
      const picks = [...selected];
      const params = {...basis, item_ids:picks.filter(it => !it.pending_id).map(it => it.item_id),
        pending_ids:picks.filter(it => it.pending_id).map(it => it.pending_id)};
      view.submit("Checking your selection…", async () => {
        output.replaceChildren();
        const data = await view.call("review","preview",params);
        if (!view.here()) return;
        const name = data.retry_count ? "Confirm " + num(data.retry_count) + (data.retry_count === 1 ? " retry" : " retries") : "Get saved passages";
        const apply = button(name, () => view.submit("Applying your selection…", async () => {
          const result = await view.call("review", "repair", {...params, confirm:true, preview_id:data.preview_id});
          if (!view.here()) return;
          for (const it of picks) {
            if (result.retried.includes(it.pending_id)) Object.assign(it, {status:"queued", action:null, reason:"queued"});
          }
          selected.clear();
          update();
          render();
          output.replaceChildren(head("Selection results"), paragraph(result.message));
          if (result.evidence.length) {
            output.append(copy("Copy passages with sources", () => result.evidence.map(sourceLine).join("\n\n"), view));
            const lines = group("");
            output.append(lines);
            list(lines, result.evidence, (entry) => match(view, entry));
          }
          if (result.retried.length) {
            output.append(sub("Queue items " + result.retried.map(num).join(", ") + " are back in Activity."));
            refreshActivity().catch(() => {});
            // The retry has already succeeded. Keep its receipt even if a fresh scan fails.
            try {
              const updated = await view.call("review", "coverage", basis);
              if (!view.here()) return;
              const refreshed = reviewCoverage(view, updated, basis, output);
              resultContainer.replaceWith(refreshed);
            } catch {
              if (!view.here()) return;
              resultContainer.replaceChildren(output, sub("Could not refresh the totals. Run the coverage check again."));
            }
          }
          view.reveal(output);
        }), "primary");
        output.replaceChildren(head("Before you continue"), paragraph(data.message));
        const detail = el("ul", "study-items");
        for (const it of picks) {
          const skip = data.skipped.find((s) => it.pending_id ? s.pending_id === it.pending_id : s.item_id === it.item_id);
          const caption = skip ? "Skip (" + nice(skip.reason) + ")" : it.pending_id ? "Retry save" : "Read locally";
          detail.append(el("li", "", caption + " · " + (it.title || it.item_id || "Queue item " + it.pending_id)));
        }
        output.append(detail);
        if (data.evidence_count || data.retry_count) output.append(apply);
        view.reveal(output);
      });
    }
    filter.control.addEventListener("change", render);
    update();
    render();
    return result;
  }

  register("coverage", "Research", "Check coverage", (view) => {
    const scope = shelf("coverageShelf");
    const videos = flag("Videos only", "coverageVideos");
    const run = researchState.runId;
    const options = [["library", "Check readiness"], ["digest","Compare with IDs or an export"]];
    if (run) options.unshift(["run","Compare with the open research run"]);
    const mode = choice("Check", "coverageBasis", options);
    const context = sub(run ? researchState.view?.report?.title || researchState.view?.question || run : "");
    const ids = field("Source IDs", "textarea", "coverageIds");
    ids.control.rows = 4;
    ids.control.maxLength = 512000;
    ids.control.placeholder = "Paste the IDs the report used, one per line.";
    const file = field("Or open a local file", "file", "coverageFile");
    file.control.accept = ".txt,.jsonl,.json";
    const digest = group("study-stack", ids.box, file.box,
      sub("Use a text list, JSONL or a finished export index. Only exported items count in an index. Up to 8 MB."));
    const output = group("");
    const input = form(() => view.submit("Checking saved sources and the capture queue…", async () => {
      const basis = {...scope.params(), videos_only:videos.control.checked};
      if (mode.control.value === "run") basis.run_id = run;
      if (mode.control.value === "digest") {
        const fileData = file.control.files[0];
        if (!fileData && !ids.control.value.trim()) throw new Error("Paste the IDs or choose a file to compare.");
        basis.covered_ids = fileData ? await readIds(fileData) : coverageIds(ids.control.value);
      }
      const data = await view.call("review", "coverage", basis);
      if (!view.here()) return;
      output.replaceChildren(reviewCoverage(view, data, basis));
      view.status(data.partial ? "Coverage is incomplete." : "Checked " + num(data.total) + (data.total === 1 ? " save." : " saves."), !!data.partial);
      view.reveal(output);
    }), row(scope.box, mode.box), context, digest, row(videos.box, primary("Check coverage")));
    function changed() {
      output.replaceChildren();
      context.hidden = mode.control.value !== "run";
      digest.hidden = mode.control.value !== "digest";
      view.status("");
    }
    input.addEventListener("input", changed);
    mode.control.addEventListener("change", changed);
    ids.control.addEventListener("input", () => { file.control.value = ""; });
    file.control.addEventListener("change", () => { if (file.control.files.length) ids.control.value = ""; });
    changed();
    view.node.append(sub("Find missing sources, uncited transcripts and failed saves. Checking never starts a download."), input, output);
  });

  function readTime(raw) {
    const value = raw.trim();
    if (!/^(?:\d+:){0,2}\d+(?:\.\d{1,3})?$/.test(value)) return NaN;
    return value.split(":").map(Number).reduce((sum,n,i) => i && n >= 60 ? NaN : sum * 60 + n, 0);
  }
  function precise(seconds) {
    const ms = Math.round(Number(seconds) * 1000);
    return clock(ms / 1000) + (ms % 1000 ? "." + String(ms % 1000).padStart(3,"0") : "");
  }
  register("sponsors", "Reader", "Tag sponsor reads", (view) => {
    const item = state.selectedYoink;
    const item_id = videoIdOf(item);
    const from = field("Start", "text", "sponsorFrom");
    const to = field("End", "text", "sponsorTo");
    const name = field("Label", "text", "sponsorLabel");
    name.control.placeholder = "Sponsor";
    name.control.maxLength = 120;
    for (const entry of [from,to]) {
      entry.control.placeholder = "0:00";
      entry.control.required = true;
      entry.control.maxLength = 18;
    }
    const found = group("study-stack");
    const totals = group("");
    const hint = sub("Use seconds or minutes and seconds, like 1:25.");
    hint.id = "sponsorTimeHint";
    for (const entry of [from,to]) entry.control.setAttribute("aria-describedby",hint.id);
    const editor = form(() => {
      const start = readTime(from.control.value);
      const end = readTime(to.control.value);
      if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) {
        return view.status("Enter a start and a later end, in seconds or as minutes and seconds.", true);
      }
      change("add", {start, end, label:name.control.value.trim() || "Sponsor"});
    }, group("study-time-form",from.box,to.box,name.box,hint), row(primary("Save tag")));
    function change(action, params) {
      view.submit("Updating sponsor reads…", async () => {
        const data = await view.call("sponsors",action,{item_id,...params});
        if (!view.here()) return;
        paint(data);
        if (action === "add") editor.reset();
        view.status({
          add:"Tag saved. The transcript is unchanged.",
          delete:"Removed the manual tag.",
          dismiss:"Kept this chapter. Any manual tags still apply.",
          restore:"Cleared the exception. Current sponsor chapters will be skipped."
        }[action]);
        view.reveal(found);
        if (state.filters.skip_sponsors === "skip") loadLibrary({reset:true,jobs:false}).catch(() => {});
      });
    }
    function paint(data) {
      totals.replaceChildren(stats([["Skipped lines",data.excluded_cues],
        ["Seconds tagged",data.excluded_seconds], ["Words left",data.word_count]]));
      const ranges = data.ranges || [];
      const tags = group("");
      const suggest = button("Look for disclosures", () => view.submit("Reading saved lines…", async () => {
        const data = await view.call("sponsors","suggest",{item_id});
        if (view.here()) { paint(data); view.reveal(found); }
      }), "ghost");
      const draw = (tag) => {
        const {start,end} = tag;
        const guess = tag.source === "disclosure";
        const line = group("study-source-row",
          group("study-item-info", point(item_id, start, precise(start) + " to " + precise(end)), sub(tag.label)),
          label(guess ? "Suggestion" : tag.source === "chapter" ? "Chapter" : "Manual"));
        if (tag.source === "manual") line.append(button("Remove", () => change("delete",{start,end}),"ghost"));
        if (tag.source === "chapter") {
          line.append(button("Keep chapter", () => change("dismiss",{start,end,label:tag.label}), "ghost"));
        }
        if (guess) line.append(button("Review", () => {
          from.control.value = precise(start);
          to.control.value = precise(end);
          name.control.value = "Sponsor";
          from.control.focus();
          view.status("The suggestion covers one line. Adjust the end before saving.");
        }));
        return line;
      };
      list(tags,ranges,draw,"No sponsor reads tagged in this transcript.");
      found.replaceChildren(row(head("Tagged ranges"),suggest),tags);
      if (data.dismissed_chapters?.length) {
        const kept = group("");
        list(kept, data.dismissed_chapters, ({start,end,label:chapter,active}) =>
          group("study-source-row", group("study-item-info",
            active ? point(item_id,start,precise(start) + " to " + precise(end)) : bold("Chapter changed"),
            sub(chapter)),
            button(active ? "Skip chapter again" : "Clear old choice", () => change("restore",{start,end}), "ghost")));
        found.append(head("Kept chapters"), sub("Manual tags still apply within these times."), kept);
      }
      if (data.suggestions) {
        const rows = group("");
        list(rows,data.suggestions,draw,"No other disclosures found.");
        found.prepend(head("Possible disclosures"),sub("Only saved tags and explicit sponsor chapters affect filtering."),rows);
      }
    }
    view.node.append(bold(item.title || item_id), sub("Choose Skip tagged sponsor reads in Library filters to leave these lines out of searches. The original timestamps stay in place."), totals, editor, found);
    view.submit("Reading tags…", async () => paint(await view.call("sponsors","list",{item_id})));
  });
})(UoinkStudy);
