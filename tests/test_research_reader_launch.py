"""The reader opens the requested line even beyond the initial chunk."""
from tests.test_dashboard_theme_reader import run_js
from tests.test_rehaul_library_reader import item


def test_initial_library_waits_for_the_first_count_and_page():
    from tests.test_dashboard_theme_reader import DASHBOARD
    from html.parser import HTMLParser

    controls = {}
    class Capture(HTMLParser):
        def handle_starttag(self, tag, attrs):
            data = dict(attrs)
            if data.get("id") in {"libraryCount", "loadMore"}:
                controls[data["id"]] = data["class"].split()

    Capture().feed(DASHBOARD)
    assert "hidden" in controls["libraryCount"] and "hidden" in controls["loadMore"]


def test_dashboard_carries_only_valid_replay_ranges(item):
    ranges = [{"start_seconds": n * 10, "end_seconds": n * 10 + 6, "intensity": .8, "raw": "never"}
              for n in range(7)]
    status, data = item({"replay_peaks": [None, {"start_seconds": 3, "end_seconds": 2, "intensity": .7},
                         {"start_seconds": 0, "end_seconds": 150, "intensity": .9}, *ranges],
                         "duration_seconds": 100})
    assert status == 200
    assert data["details"]["replay_peaks"] == [
        {"start_seconds": n * 10, "end_seconds": n * 10 + 6, "intensity": .8} for n in range(5)]
    assert "replay_peaks" not in item({"replay_peaks": [{"start_seconds": "x"}]})[1]["details"]


def test_late_link_loads_enough_transcript_and_focuses_the_right_line():
    result = run_js(r'''(() => {
      state.activeTab = "yoink";
      globalThis.requestAnimationFrame = cb => cb();
      globalThis.loadReaderImages = () => {};
      globalThis.scrollBehavior = () => "smooth";
      globalThis.innerHeight = 844;
      const transcript = Array.from({length: 715}, (_, i) => ({start:i*8, end:i*8+1, text:"Sentence " + i}));
      const before = readerTranscriptHtml({source_type:"video"}, {transcript});
      const visible = [];
      let focus, scrolled, motion, calls = 0;
      function add(html) {
        for (const m of html.matchAll(/data-reader-seconds="([0-9.]+)"/g)) {
          const n = Number(m[1]);
          visible.push({dataset:{readerSeconds:m[1]},setAttribute(){},removeAttribute(){},querySelector(){return null},
            classList:{add(){},remove(){}},focus(){focus=n}, getBoundingClientRect(){return {top:18400}},
            scrollIntoView({behavior}){scrolled=n;motion=behavior}});
        }
      }
      add(before);
      const initial = visible.length;
      const list = {insertAdjacentHTML(_, text){calls++;add(text)}};
      const more = {closest:()=>({previousElementSibling:list,remove(){}})};
      document.querySelectorAll = s => s === ".reader-para[data-reader-seconds]" ? visible : [];
      document.querySelector = s => s.includes("data-reader-more") ? more : null;
      els.yoinkDetail.querySelector = document.querySelector;
      revealReaderMoment(433*8+.5);
      return {initial, total:visible.length, focus, scrolled, motion, calls, left:readerPendingRows.length};
    })()''')
    assert result["initial"] == 200
    assert result["focus"] == result["scrolled"] == 3464
    assert result["motion"] == "instant"
    assert result["calls"] == 1
    assert 434 <= result["total"] < 715 and result["left"] + result["total"] == 715


def test_reader_draws_only_through_the_target_even_with_hundreds_of_untimed_rows():
    got = run_js(r'''(() => {
      const shots = Array.from({length: 733}, () => ({seconds:null}));
      readerPendingRows = [{seconds: 300}, ...shots];
      const current = readerRowsToReveal(302, true);
      readerPendingRows = [...shots, {seconds: 674}, {seconds: 704}];
      return [current, readerRowsToReveal(25, true), readerRowsToReveal(25, false), readerRowsToReveal(710, true)];
    })()''')
    assert got == [1, 0, 734, 735]


def test_replays_link_to_a_real_timed_transcript_and_do_not_leak_between_items():
    got = run_js(r'''(() => {
      const row = {source_type:"video",platform:"youtube"};
      const transcript = [{start:0, end:2, text:"First."},{start:65, end:78, text:"High tide."}];
      const replay_peaks = [{start_seconds:65.2,end_seconds:77.99,intensity:.75},
                            {start_seconds:0,end_seconds:2,intensity:.3}];
      return [readerTranscriptHtml(row,{transcript,replay_peaks}),readerTranscriptHtml(row,{transcript}),
              readerTranscriptHtml(row,{transcript:[],replay_peaks}),
              readerTranscriptHtml(row,{transcript:[{text:"No clocks."}],replay_peaks})];
    })()''')
    assert 'data-reader-replay="65.2"' in got[0] and "1:05" in got[0]
    assert 'data-reader-replay="0"' in got[0]
    assert all("data-reader-replay" not in value for value in got[1:])


def test_copied_passage_keeps_time_and_safe_source_but_excludes_local_paths():
    got = run_js(r'''(() => {
      const row={title:"Harbor pilot", video_id:"seaway00001"};
      const text="The marker is on the right.";
      return [readerPassageText(row,text,65.5,"https://www.youtube.com/watch?v=seaway00001&t=63s"),
              readerPassageText(row,text,0,"file:///private/chart.md"),
              readerPassageText(row,text,0,"javascript:alert(1)")];
    })()''')
    assert got[0] == "The marker is on the right.\nHarbor pilot · 1:05\nhttps://www.youtube.com/watch?v=seaway00001&t=63s"
    assert got[1:] == ["The marker is on the right.\nHarbor pilot · 0:00"] * 2


def test_jump_to_a_replay_is_a_shareable_dashboard_route():
    assert run_js(r'''(() => {
      const routes = [];
      state.selectedYoink = {video_id: "seaway00001"};
      navigateTo = hash => routes.push(hash);
      jumpToReaderReplay("0");
      jumpToReaderReplay("3.2");
      jumpToReaderReplay("-2");
      jumpToReaderReplay("bad");
      return routes;
    })()''') == ["#item/seaway00001?t=0", "#item/seaway00001?t=3.2"]


def test_older_clip_without_a_match_time_uses_the_first_whole_phrase():
    result = run_js(r'''(() => {
      const transcript = [
        {start:10,end:11,text:"Ready."},
        {start:11,end:12,text:"Start the engine."},
        {start:12,end:13,text:"Art in action."},
        {start:13,end:14,text:"Use C++."}];
      const row = {passage_verified:true,
        passage:{start:10, end:14, text:transcript.map(c=>c.text).join(" ")}};
      const groups = readerParagraphs({transcript});
      return ["art", "start", "C++", "a.t", "engineer", "in act"].map(
        query => readerPassageAt(groups, 10, row, query).seconds);
    })()''')
    assert result == [12, 11, 13, 10, 10, 10]


def test_copy_from_inside_the_clip_starts_at_the_stored_cue():
    results = run_js(r'''(() => {
      const row = {video_id:"seaway00001",source_type:"video",passage_verified:true,
        passage:{timestamp_seconds:81.12, end:98.01, text:"Check the harbor. Use a red marker on the right. Next."}};
      const transcript = [
        {start:81.12,end:82.5,text:"Check the harbor."},
        {start:82.51,end:84,text:"Use a red marker",deep_link:"https://youtu.be/seaway00001?t=80s"},
        {start:84.1,end:86,text:"on the right."},
        {start:86.1,end:87,text:"Next."},
        {start:101,end:102,text:"Too late."}];
      const groups = readerParagraphs({transcript});
      return [
        readerPassageAt(groups, 81.12, row, "red marker on"),
        readerPassageAt(groups, 82.51, row, ""),
        readerPassageAt(groups, 81.12, row, "Too late"),
        readerPassageAt(groups, 81.12, {...row,passage_verified:false}, "red marker"),
        readerPassageAt(groups, 86.1, row, "red marker"),
      ];
    })()''')
    for result in results[:2]:
        assert result["seconds"] == 82.51
        assert result["link"] == "https://youtu.be/seaway00001?t=80s"
        assert result["text"] == "Use a red marker on the right."
        assert result["before"] + result["text"] + result["after"] == "Check the harbor. Use a red marker on the right. Next."
    assert [r["seconds"] for r in results[2:]] == [81.12, 81.12, 86.1]


def test_hook_help_is_by_the_filter_and_the_focus_ring_stays_inside_the_reader():
    from tests.test_dashboard_theme_reader import DASHBOARD
    ui = DASHBOARD.split('id="libraryMoreFilters"', 1)[1]
    assert "What's a hook?" in ui.split("</details>", 1)[0]
    assert "What's a hook?" not in ui.split('class="library-summary-actions"', 1)[1].split('class="health-legend"', 1)[0]
    assert "outline-offset: -2px;" in DASHBOARD.split(".reader-para.is-current", 1)[1].split("}", 1)[0]


def test_saved_list_precedes_optional_suggestions_until_opened():
    from tests.test_dashboard_theme_reader import DASHBOARD
    button = DASHBOARD.split('id="librarySuggestions"', 1)[1].split(">", 1)[0]
    assert 'aria-expanded="false"' in button and 'aria-controls="homeShelves"' in button
    assert run_js(r'''(() => {
      const button = getEl("librarySuggestions");
      button.setAttribute("aria-expanded", "false");
      toggleLibrarySuggestions(button);
      const opened = button.getAttribute("aria-expanded");
      toggleLibrarySuggestions(button);
      return [opened, button.getAttribute("aria-expanded")];
    })()''') == ["true", "false"]


def test_phone_queue_metadata_wraps_and_cancel_all_is_secondary():
    from tests.test_dashboard_theme_reader import DASHBOARD
    import re
    css = DASHBOARD.split("</style>")[0]
    assert re.search(r"\.capture-row \.card-source\s*{[^}]*white-space:\s*normal", css)
    assert re.search(r"\.capture-row \.state-sep\s*{[^}]*display:\s*none", css)
    assert 'class="button ghost" type="button" id="cancelAll"' in DASHBOARD


def test_missing_covers_show_the_saved_kind_and_only_real_running_times():
    cards = run_js(r'''(() => [
      cardHtml({video_id:"tide0000001", title:"Sailing", source_type:"video",
        platform:"youtube", duration_seconds:2151, thumbnail_url:"https://external.example/pixel"}),
      cardHtml({video_id:"tide0000002", title:"Radio", source_type:"episode", duration_seconds:3664}),
      cardHtml({video_id:"note1", title:"Chart", source_type:"note", duration_seconds:99}),
      cardHtml({video_id:"lost", title:"New clip", source_type:"video", duration_seconds:null})])()''')
    assert 'data-cover-kind="video"' in cards[0] and '35:51' in cards[0]
    assert 'data-cover-kind="podcast"' in cards[1] and '1:01:04' in cards[1]
    assert 'data-cover-kind="note"' in cards[2]
    assert all("cover-duration" not in row for row in cards[2:])
    assert all("external.example" not in row and "--:--" not in row for row in cards)
