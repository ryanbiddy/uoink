// Reports and snapshots stay local. Only the explicit YouTube button refreshes
// metadata. A stopped or rate-limited batch never continues on its own.
((ui) => {
  "use strict";
  const {el, group, row, block, sub, head, paragraph, bold, label, button, choice, flag,
    shelf, form, primary, stats, list, point, external, register, call, num, nice, id} = ui;
  const sources = {saved:"Capture", local_edit:"Local edit", youtube_data_api:"YouTube Data API",
    yt_dlp:"YouTube check"};
  const changes = {title:"Title changed", local_title:"Renamed locally", thumbnail:"YouTube image changed",
    thumbnail_file:"Saved image file differs"};
  const categories = [
    ["outliers", "Outliers"], ["repeat_channels", "Repeat outliers by channel"],
    ["hooks", "Opening lines"], ["questions", "Audience questions"],
    ["changes", "Changes over time"], ["videos", "All saved videos"],
  ];
  const empty = {
    outliers:"No video has twice the median views of at least three comparable videos yet.",
    repeat_channels:"No channel has two comparable outliers yet.",
    hooks:"No timed openings found for the outliers.",
    questions:"No repeated questions in the saved comments.",
    changes:"No changes to compare yet. Save another snapshot after a new capture or a title edit.",
    videos:"No videos on this shelf.",
  };
  const source = key => sources[key] || "Source unknown";
  const stamp = raw => {
    const date = new Date(raw);
    if (!raw || !Number.isFinite(date.valueOf())) return "Date unknown";
    return date.toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"});
  };
  function age(item, comparison) {
    if (item.age_hours != null && (comparison === "hours" || (!comparison && item.age_hours < 168))) {
      return num(Math.round(item.age_hours * 10) / 10) + " h after upload";
    }
    return item.age_days != null ? "Day " + num(item.age_days) : "Upload date unknown";
  }
  function more(title, ...items) {
    const details = el("details", "study-disclosure");
    details.append(el("summary", "", title), ...items);
    return details;
  }
  function issues(result) {
    const problems = result.issues || [];
    if (!problems.length) return null;
    return more("Check these saves (" + num(problems.length) + " shown)", ...problems.map(issue => {
      const line = [issue.video_id, nice(issue.code), issue.error];
      if (issue.retry_after_seconds != null) line.push("Wait " + num(issue.retry_after_seconds) + " seconds.");
      return sub(line.filter(Boolean).join(" · "));
    }));
  }
  function changeLabels(item) {
    const labels = (item.changes || []).map(key => label(changes[key] || nice(key),
      ["local_title","thumbnail_file"].includes(key) ? "" : "ok"));
    const nodes = labels.length ? [row(...labels)] : [];
    if (item.changes?.includes("thumbnail_file")) nodes.push(sub("Saving an image again can change the file even when it looks the same."));
    return nodes;
  }
  function comparison(video, timeline) {
    const info = [video.channel, {short:"Short", video:"Video", unconfirmed:"Format uncertain"}[video.format]];
    const title = group("study-item-info", bold(video.title || video.video_id), sub(info.filter(Boolean).join(" · ")));
    const score = video.ratio != null ? el("strong", "study-ratio",
      (video.outlier_suppressed ? "Possible " : "") + video.ratio.toFixed(2) + "×") : null;
    const box = block(row(title,score));
    if (video.comparison_is_historical) {
      box.prepend(label("Earlier comparison","warning"));
      box.append(sub("Latest observation · " + stamp(video.latest_observed_at) + " · " +
        (video.latest_title || "Title unknown") + " · " + (video.latest_views == null ? "Views unknown" : num(video.latest_views) + " views")));
    }
    if (video.local_title) box.append(sub("Renamed locally · " + video.local_title));
    if (score) {
      const chart = group("study-bars");
      const max = Math.max(video.views, video.baseline_views);
      for (const [caption,value] of [["Views",video.views], ["Median",video.baseline_views]]) {
        const bar = el("span", "study-bar");
        bar.style.width = (value / max * 100) + "%";
        chart.append(group("study-measure", el("span","",caption), group("study-track",bar), bold(num(value))));
      }
      box.append(chart);
    } else {
      box.append(paragraph((video.views == null ? "View count unavailable" : num(video.views) + " views") +
        (video.observations ? ". No comparison yet." : ". Save a snapshot to record this video.")));
    }
    const note = [age(video,video.comparison), stamp(video.observed_at)];
    if (video.estimate || video.uncertain) note.push("Rough age");
    box.append(sub(note.join(" · ")));
    const reason = {unconfirmed_format:"Format unknown", channel_unconfirmed:"Channel ID unknown",
      rough_age:"Too early to compare by date alone"};
    if (video.suppression_reasons?.length) {
      box.append(sub("Estimate only. " + video.suppression_reasons.map(r => reason[r] || nice(r)).join(" · ") + "."));
    }
    if (video.baseline?.length) {
      const related = video.baseline.map(peer => row(point(peer.video_id,null,peer.video_id),
        sub(age(peer,video.comparison)), bold(num(peer.views) + " views")));
      box.append(more("Compare " + num(related.length) + " other videos", ...related));
    }
    box.append(row(button("View history", () => timeline(video.video_id)), point(video.video_id),
      external(video.url,"YouTube")));
    return box;
  }

  function reportRow(key, item, timeline) {
    if (key === "questions") {
      return block(head(item.question),
        sub(num(item.video_count) + " videos · " + num(item.comment_count) + " sampled comments"),
        more("Read examples", ...item.examples.map(ex => group("study-passage", paragraph(ex.text),
          row(point(ex.video_id,null,ex.video_id), external(ex.url,"Open comment"))))));
    }
    if (key === "repeat_channels") {
      return block(head(item.channel), paragraph(num(item.count) + " outliers"),
        ...item.video_ids.map(key => row(point(key,null,key),button("View history",()=>timeline(key)))));
    }
    const links = row(button("View history",()=>timeline(item.video_id)), point(item.video_id));
    if (key === "hooks") {
      return block(row(label(item.pattern), bold(item.title)),el("blockquote","",item.text),
        sub(item.channel + " · " + item.ratio.toFixed(2) + "× the median views"),
        row(point(item.video_id,item.start_seconds), external(item.url,"Open on YouTube")));
    }
    if (key === "changes") {
      const box = block(...changeLabels(item), head(item.title),
        sub([item.channel, stamp(item.observed_at), source(item.source)].join(" · ")));
      if (item.changes.includes("title") || item.changes.includes("local_title")) {
        box.append(sub("Earlier · " + source(item.before_title_source)), paragraph(item.before_title),
          sub("Later · " + source(item.source)), paragraph(item.after_title));
      }
      box.append(links);
      return box;
    }
    return comparison(item, timeline);
  }

  register("channels","Research","Compare channels",(view) => {
    const scope = shelf("channelShelf");
    const thumbnails = flag("Check YouTube thumbnails too", "channelImages");
    const results = group("study-result");
    const runReport = primary("View report");
    const receipt = group("study-receipt");
    const scroll = id("studyContent");
    let pending;
    async function cancel() {
      if (pending) await call("channels", "cancel", {request_id:pending});
    }
    view.cleanup.push(() => cancel().catch(()=>{}));
    function run(action, params, render) {
      const prompt = {report:"Comparing saved videos…", snapshot:"Recording saved counts…",
        refresh:"Checking YouTube…", timeline:"Reading this video’s history…"}[action];
      const request_id = crypto.randomUUID().replaceAll("-", "");
      return view.submit(prompt, async () => {
        pending = request_id;
        try {
          const result = await view.call("channels",action,{...params,request_id});
          if (view.here()) render(result);
        } finally {
          if (pending === request_id) pending = null;
        }
      },action === "timeline" ? null : cancel);
    }
    function record(action, offset=0, images=thumbnails.control.checked) {
      const live = action === "refresh";
      const params = {...scope.params(), offset, limit:live ? 10 : 1000};
      if (live) params.thumbnails = images;
      run(action, params, result => {
        results.replaceChildren();
        runReport.textContent = "View report";
        receipt.replaceChildren(head(result.cancelled ? "Stopped" : (live ? "YouTube check" : "Saved snapshot")),
          paragraph(num(result.added) + (result.added === 1 ? " new observation" : " new observations") +
            " · " + num(result.unchanged) + " unchanged · " + num(result.skipped) + " skipped"));
        if (live) receipt.append(sub(num(result.lookups) + " lookups · " + num(result.api_requests) +
          " API requests · " + num(result.thumbnail_requests) + " thumbnail requests"));
        const warning = issues(result);
        if (warning) receipt.append(warning);
        if (result.hidden) receipt.append(sub(num(result.hidden) + " hidden saves excluded."));
        if (result.next_offset != null) {
          const remaining = Math.max(0,result.total-result.next_offset);
          const next = button(live ? "Continue YouTube check" : "Continue snapshot",
            () => record(action,result.next_offset,images));
          receipt.append(sub(num(remaining) + " remaining. Continue with the same shelf contents."),row(next));
        }
        view.reveal(receipt);
        view.status(result.cancelled ? "Stopped. Completed observations are saved." : "View the report to compare the saved counts.");
      });
    }

    const overview = group("study-stack");
    const history = group("study-stack");
    history.hidden = true;
    let returnTop = 0, returnLink;
    function timeline(videoId, offset = 0) {
      if (history.hidden) {
        returnTop = scroll.scrollTop;
        returnLink = document.activeElement;
      }
      run("timeline", {...scope.params(), video_id:videoId, offset, limit:100}, data => {
        const back = button("Back to comparison", () => {
          history.hidden = true;
          overview.hidden = false;
          scroll.scrollTop = returnTop;
          if (returnLink?.isConnected) returnLink.focus({preventScroll:true});
          view.status("");
        });
        const body = group("");
        overview.hidden = true;
        history.hidden = false;
        history.replaceChildren(row(back, point(videoId)), head(data.title || data.video_id),
          sub([data.channel, num(data.total) + (data.total === 1 ? " observation" : " observations")].filter(Boolean).join(" · ")), body);
        list(body, data.observations, it => {
          const snapshot = block(row(bold(stamp(it.observed_at)),label(source(it.source))),
            paragraph(it.title || "Title unavailable"));
          if (it.source !== "local_edit") {
            snapshot.append(sub((it.views == null ? "Views unknown" : num(it.views) + " views") + " · " + age(it)));
          }
          snapshot.append(...changeLabels(it));
          if (it.thumbnail_sha256) snapshot.append(sub((it.thumbnail_source === "youtube" ?
            "Checked YouTube image" : "Saved image") + " · SHA-256 " + it.thumbnail_sha256.slice(0,12)));
          return snapshot;
        }, "No observations yet. Return to the comparison and save a snapshot.");
        if (offset || data.next_offset != null) {
          history.append(row(offset ? button("Newer observations", () => timeline(videoId,offset-100)) : null,
            data.next_offset == null ? null : button("Older observations", () => timeline(videoId,data.next_offset))));
        }
        scroll.scrollTop = 0;
        view.status("");
        requestAnimationFrame(() => { if (view.here() && !history.hidden) back.focus({preventScroll:true}); });
      });
    }
    function report(offset = 0) {
      run("report", {...scope.params(), limit:100, offset}, data => {
        const body = group("study-stack");
        const choiceView = choice("Show", "channelView", categories,
          offset || !data.outlier_count ? "videos" : "outliers");
        const details = more("How this works", ...(data.caveats || []).map(sub));
        receipt.replaceChildren();
        runReport.textContent = "Update report";
        const counts = stats([["Videos",data.analyzed], ["Compared",data.comparable],
          ["Outliers",data.outlier_count], ["Changed",data.changed_count]]);
        counts.classList.add("study-compact");
        results.replaceChildren(counts);
        if (data.comparison_limited) results.append(sub("The comparison stopped at its lookup limit. Use a smaller shelf to compare the remaining videos."));
        if (data.total > 1000) results.append(paragraph("This report covers the first 1,000 videos by ID. Pick a smaller shelf to see the rest."));
        if (data.hidden) results.append(sub(num(data.hidden) + " hidden saves excluded."));
        const warning = issues(data);
        if (warning) results.append(warning);
        if (data.suppressed_count) details.append(sub(num(data.suppressed_count) +
          " possible outliers excluded because the channel, format or age was uncertain."));
        results.append(choiceView.box, body, details);
        function show() {
          const key = choiceView.control.value;
          const entries = data[key] || [];
          const lines = group("");
          body.replaceChildren();
          if (key === "questions") body.append(sub(num(data.comments_scanned) + " saved comments across " +
            num(data.videos_with_comments) + " videos. Questions with similar wording are grouped together."));
          if (key === "hooks") body.append(sub("Opening lines from the first 30 seconds of outliers. You can use them for ideas. The comparison can’t tell you why a video did well."));
          if (key === "changes") body.append(sub("YouTube title or image changes on " + num(data.creator_changed_count) +
            " videos. Local edits and differences in saved files are marked separately."));
          if (key === "outliers" || key === "videos") body.append(sub("Outliers have at least twice the median views of 3 to 20 comparable videos on the same channel."));
          if (key !== "videos" && entries.length === 100) body.append(sub("Showing the first 100 results. Choose a smaller shelf for more detail."));
          if (key === "videos" && (data.next_offset != null || offset)) {
            body.append(row(offset ? button("Earlier videos", () => report(offset-100)) : null,
              sub(num(offset+1) + "–" + num(offset+entries.length) + " of " + num(data.analyzed)),
              data.next_offset == null ? null : button("More videos", () => report(data.next_offset))));
          }
          body.append(lines);
          list(lines, entries, it => reportRow(key,it,timeline), empty[key]);
        }
        choiceView.control.addEventListener("change",show);
        show();
        view.status(data.analyzed === 0 ? "No visible saved videos in this selection."
          : !data.observations ? "Save a snapshot to begin comparing views." : "");
        view.reveal(offset ? choiceView.control : results);
      });
    }
    const update = more("Check YouTube for updates",
      paragraph("Send up to 10 saved video IDs to YouTube for fresh counts and titles. This uses your API quota if a key is set. Otherwise Uoink spaces out requests."),
      thumbnails.box, sub("Checking images also requests each thumbnail from i.ytimg.com."),
      row(button("Check up to 10 videos", () => record("refresh"))));
    const controls = form(() => report(), scope.box,
      row(button("Save snapshot", () => record("snapshot")),runReport));
    scope.control.addEventListener("input", () => {
      view.status("");
      runReport.textContent = "View report";
      results.replaceChildren();
      receipt.replaceChildren();
    });
    overview.append(paragraph("Record views and titles from your saves. Compare videos at a similar age and look for questions that come up again."),
      controls, update, receipt, results);
    view.node.append(overview, history);
  });
})(UoinkStudy);
