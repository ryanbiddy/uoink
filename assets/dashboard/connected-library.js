// Connected library: Settings > Manage devices and Library > Connected library.
// Every action goes to the owner-only /workbench "connected" group. Nothing is
// shared until the owner confirms. Saved text from either computer is
// untrusted and only ever set as text. Invitation links stay in memory and
// on screen for their short life. They are never logged or put in this
// page's address.
((ui) => {
  "use strict";
  const {el, group, row, block, sub, head, paragraph, bold, label, button, field, flag, primary,
    stats, external, copy, register, clock, num, nice} = ui;
  const PORT = 5386;
  const PAGE = 25;
  const LINES = 50;
  const CHUNK = 256 * 1024;
  const MEDIA_LIMIT = 200 * 1024 * 1024;
  const NAME = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?";
  const ADDRESS = new RegExp("^https://" + NAME + "\\." + NAME + "\\.ts\\.net(?::8443)?$");
  const INVITE = new RegExp("^https://" + NAME + "\\." + NAME + "\\.ts\\.net(?::8443)?/#[A-Za-z0-9_-]{43}$");
  const RETRY = new Set(["busy", "peer_offline", "operation_failed"]);
  const MESSAGES = {
    busy: "Uoink is busy with another library task. Try again in a moment.",
    peer_offline: "The other computer is asleep or offline. Words it already sent are still here. Try again when it’s awake.",
    not_paired: "That device isn’t paired anymore. Pair it again from Manage devices.",
    disabled: "Sharing is off. Turn on sharing in Settings > Manage devices first.",
    item_missing: "That save was hidden or removed. Search again.",
    sync_reset: "The other computer needs to pair again. Disconnect on both computers, then pair them.",
    pairing_unreadable: "Restore connected/device.json from a backup in the Uoink data folder, then choose Resume sharing.",
    disconnect_pending: "Disconnecting was interrupted. Choose Disconnect again to finish.",
    already_paired: "The other computer has confirmed the pairing. Check status to see it.",
    paused: "Sharing is paused. Try again after it resumes.",
    private_only: "Check Tailscale Serve on the other computer. Your pairing is still here.",
    operation_failed: "Uoink couldn’t finish that. Check the library and try again.",
  };
  function explain(error) {
    const code = error?.data?.code;
    if (MESSAGES[code]) return MESSAGES[code];
    if (error instanceof TypeError) return "Uoink isn’t answering. Check that it’s running, then try again.";
    return error?.message || "Could not finish. Try again.";
  }
  const aborted = (error) => error?.name === "AbortError";
  const send = (view, action, params = {}) => view.call("connected", action, params);

  // A failed step keeps its message in the status line. Steps that can work
  // on a second try also get a Try again button where their result belongs.
  function run(view, message, work, host) {
    return view.submit(message, async () => {
      try {
        await work();
      } catch (error) {
        if (aborted(error) || !view.here()) return;
        const text = explain(error);
        if (host && RETRY.has(error?.data?.code)) {
          host.replaceChildren(block(paragraph(text), button("Try again", () => run(view, message, work, host))));
        }
        throw new Error(text);
      }
    });
  }
  function aria(node, name) {
    node.setAttribute("aria-label", name);
    return node;
  }
  function megabytes(size) {
    const mb = size / (1024 * 1024);
    return (mb >= 10 ? Math.round(mb) : mb.toFixed(1)) + " MB";
  }
  function when(value, withTime = false) {
    const date = typeof value === "number" ? new Date(value * 1000) : new Date(String(value || ""));
    if (Number.isNaN(date.getTime())) return String(value || "");
    return withTime ? date.toLocaleString() : date.toLocaleDateString();
  }
  const kinds = {video: "Video", short_video: "Short video", note: "Note", article: "Article", page: "Page",
    episode: "Episode", podcast: "Podcast", post: "Post", thread: "Thread"};
  const kindName = (kind) => kinds[kind] || nice(kind || "Save");
  const completeness = {partial: "Partly saved", empty: "No text", unknown: "Not checked"};
  // Pins and timed links use whole seconds, like the saved moments.
  function sourceAt(url, seconds) {
    if (!url) return "";
    try {
      const link = new URL(url);
      if (!["https:", "http:"].includes(link.protocol)) return "";
      if (seconds != null && /(^|\.)(youtube\.com|youtu\.be)$/.test(link.hostname)) {
        link.searchParams.set("t", Math.floor(seconds) + "s");
      }
      return link.href;
    } catch { return ""; }
  }
  function datalist(key, names) {
    const list = el("datalist");
    list.id = key;
    const seen = new Set();
    const local = [...(document.getElementById("topicFilter")?.options || [])].map((option) => option.value);
    for (const name of [...names, ...local]) {
      const clean = String(name || "").trim();
      if (!clean || seen.has(clean.toLowerCase())) continue;
      seen.add(clean.toLowerCase());
      list.append(new Option(clean, clean));
    }
    return list;
  }
  // Paged children for long lists. Returns the host so callers can place it.
  function pages(items, draw, size, start = 0) {
    const host = group("");
    const area = group("study-list");
    const nav = group("study-pager");
    let first = Math.max(0, Math.floor(start / size) * size);
    function paint(focus) {
      const end = Math.min(items.length, first + size);
      area.replaceChildren(...items.slice(first, end).map((item, index) => draw(item, index + first)));
      nav.replaceChildren();
      if (items.length > size) {
        const prev = button("Previous lines", () => { first -= size; paint(true); }, "ghost");
        const next = button("More lines", () => { first += size; paint(true); });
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
    host.append(area, nav);
    return host;
  }
  // QR code drawn locally by the vendored encoder, as DOM nodes.
  function qrCode(text, name) {
    if (typeof qrcode !== "function") return null;
    try {
      const qr = qrcode(0, "M");
      qr.addData(text);
      qr.make();
      const count = qr.getModuleCount();
      const size = count + 8;
      let path = "";
      for (let r = 0; r < count; r++) for (let c = 0; c < count; c++) if (qr.isDark(r, c)) path += "M" + (c + 4) + " " + (r + 4) + "h1v1h-1z";
      const ns = "http://www.w3.org/2000/svg";
      const svg = document.createElementNS(ns, "svg");
      svg.setAttribute("viewBox", "0 0 " + size + " " + size);
      svg.setAttribute("shape-rendering", "crispEdges");
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", name);
      svg.setAttribute("width", "220");
      svg.setAttribute("height", "220");
      const back = document.createElementNS(ns, "rect");
      back.setAttribute("width", size);
      back.setAttribute("height", size);
      back.setAttribute("fill", "#fff");
      const dots = document.createElementNS(ns, "path");
      dots.setAttribute("d", path);
      dots.setAttribute("fill", "#000");
      svg.append(back, dots);
      return group("connected-qr", svg);
    } catch { return null; }
  }
  function confirmBox(text, yes, yesName, noName, focusBack) {
    const box = group("connected-confirm study-block");
    const keep = button(noName, () => { box.remove(); focusBack?.focus(); }, "ghost");
    box.append(paragraph(text), row(button(yesName, yes, "danger"), keep));
    queueMicrotask(() => keep.focus());
    return box;
  }

  register("devices", "Connected library", "Manage devices", (view) => {
    const summary = group("connected-state");
    const notice = group("");
    const panel = group("connected-prompt");
    const body = group("connected-settings");
    view.node.append(summary, notice, panel, body);
    let status = {};
    let inviteTimer = 0, pollTimer = 0;
    function stopInvite() {
      clearInterval(inviteTimer);
      inviteTimer = 0;
      panel.replaceChildren();
    }
    view.cleanup.push(() => { stopInvite(); clearTimeout(pollTimer); });

    async function refresh() {
      const reply = await send(view, "status");
      if (!view.here()) return;
      if (reply.configured !== status.configured || reply.paused !== status.paused || !reply.enabled) stopInvite();
      status = reply;
      paint();
    }
    const check = () => run(view, "Checking devices…", refresh, summary);

    function serveCommand(port) {
      const command = "tailscale serve --bg --https=8443 http://127.0.0.1:" + port;
      const node = el("code", "connected-code");
      for (const word of command.split(" ")) {
        if (node.childNodes.length) node.append(" ");
        node.append(el("span", "", word));
      }
      return {command, node};
    }
    function certificateNotice() {
      return sub("Serve keeps access private. The HTTPS certificate puts this computer’s full Tailscale name in a permanent public certificate log.");
    }

    function serveSteps() {
      const {command, node} = serveCommand(status.port || PORT);
      const steps = el("ol", "study-steps");
      const one = el("li", "", "Install Tailscale on this computer and sign in.");
      const two = el("li");
      two.append(certificateNotice(), el("span", "", "Run this command in a terminal on this computer."), node, " ", copy("Copy command", command, view));
      const three = el("li", "", "Tailscale shows an https address that ends in .ts.net:8443. Paste it below.");
      steps.append(one, two, three);
      return group("", steps, sub("Uoink never changes your Tailscale settings. Don’t use Funnel. It makes the reader public."));
    }

    function setup() {
      if (status.warning) {
        summary.replaceChildren(block(row(label("Stopped", "warning"), bold("Sharing is off")), paragraph(status.warning)));
        const recovery = row(button("Check status", check, "ghost"));
        if (status.warning_code === "pairing_unreadable") {
          recovery.prepend(button("Resume sharing", () => change("resume", "Checking restored settings…")));
        }
        body.replaceChildren(recovery);
        return;
      }
      summary.replaceChildren(block(row(label("Off", "warning"), bold("Sharing is off")),
        paragraph("Pair one computer and one phone. They can read saved text, titles, links, comments, shelves and notes. Media stays on the computer that saved it until you ask to view it.")));
      const address = field("This computer’s private address", "text", "connectedAddress", status.address || "");
      address.control.placeholder = "https://computer.network.ts.net:8443";
      address.control.inputMode = "url";
      address.control.spellcheck = false;
      address.control.maxLength = 179;
      const agree = flag("I set up Tailscale Serve for this address and want to share my saved words with devices I pair.", "connectedAgree");
      const submit = (confirmedAddress = null) => {
        const value = address.control.value.trim().toLowerCase().replace(/\/+$/, "");
        if (!ADDRESS.test(value)) {
          view.status("Use your private https://computer.network.ts.net:8443 address.", true);
          address.control.focus();
          return;
        }
        if (!agree.control.checked) {
          view.status("Confirm that you set up Tailscale Serve and want to share first.", true);
          agree.control.focus();
          return;
        }
        run(view, "Turning on sharing…", async () => {
          const options = {address: value, confirm: true};
          if (confirmedAddress === value) options.clear = true;
          panel.replaceChildren();
          try {
            status = await send(view, "enable", options);
          } catch (error) {
            if (!view.here() || aborted(error)) return;
            if (["already_configured", "pairing_unreadable"].includes(error?.data?.code)) {
              await refresh();
              return;
            }
            if (error?.data?.code !== "stale_copies") throw error;
            const confirm = confirmBox("Old connected copies are still here. To keep them, restore connected/device.json from your backup, then choose Check status and Resume sharing. Starting over archives edits, removes the old copies and turns on sharing at " + value + ". Your original saves stay here. Uoink can’t import the archive yet.",
              () => submit(value), "Archive edits and start sharing", "Keep existing copies", address.control);
            panel.replaceChildren(confirm);
            view.reveal(confirm);
            return;
          }
          if (!view.here()) return;
          notice.replaceChildren();
          if (status.archive) notice.append(block(bold("Recovered edits"), paragraph("The archive is in connected/" + status.archive + " in the Uoink data folder.")));
          paint();
          if (status.enabled) view.status("Turned on. Pair a phone or another computer next.");
        });
      };
      const setupForm = ui.form(() => submit(), address.box, agree.box, row(primary("Turn on sharing")));
      setupForm.addEventListener("input", () => panel.replaceChildren());
      body.replaceChildren(head("Set up"), serveSteps(), setupForm, row(button("Check status", check, "ghost")), limits());
    }

    function lastUpdate() {
      const last = status.last || {};
      const lines = [];
      if (typeof last.indexed === "number") lines.push(num(last.indexed) + (last.indexed === 1 ? " save" : " saves") + " updated on this computer");
      if (status.paired && typeof last.received === "number") {
        lines.push(num(last.received) + (last.received === 1 ? " change" : " changes") + " from the other computer");
      }
      if (status.paired && !status.pending_computer && last.online === false && !last.cancelled) {
        lines.push(last.reason === "not_paired" ? MESSAGES.not_paired : last.reason === "sync_reset" ? MESSAGES.sync_reset
          : last.reason === "invalid_request" ? "Uoink couldn’t read the other computer’s changes. Check that both copies of Uoink are up to date."
          : last.reason === "paused" ? "Sharing is paused on the other computer."
          : last.reason === "private_only" ? MESSAGES.private_only
          : "The other computer didn’t answer. Words it already sent are still here.");
      }
      if (last.more) lines.push("More changes are waiting. Uoink keeps going in the background.");
      if (Array.isArray(last.skipped) && last.skipped.length) {
        const n = last.skipped.length;
        lines.push((n === 1 ? "1 save skipped." : num(n) + " saves skipped.") + " Check the original saves. Other devices may still show earlier copies.");
      }
      if (last.cancelled) lines.push("The last update stopped early. It continues on the next update.");
      return lines;
    }

    function sharing() {
      const paused = !!status.paused;
      const pending = !!status.disconnecting;
      const on = !!status.enabled;
      const state = paused ? ["Paused", "warning", "Sharing is paused"] : on ? ["On", "ok", "Sharing is on"] : ["Stopped", "warning", "Sharing is stopped"];
      const last = status.last || {};
      const updated = status.refreshing ? "Updating now…" : last.at ? when(last.at, true) : "Not yet";
      summary.replaceChildren(block(row(label(state[0], state[1]), bold(state[2])),
        status.address ? sub("Private address: " + status.address) : null,
        stats([["Computer", status.pending_computer ? "Waiting for confirmation" : status.paired ? "Computer paired" : "Not paired"],
          ["Phone", status.phone ? "Phone paired · read only" : "No phone paired"], ["Last update", updated]]),
        ...lastUpdate().map(sub)));
      if (paused && !pending) summary.append(sub("The private reader and updates are stopped. Your pairings and the copies on this computer stay, and you can still search them."));
      if (pending) summary.append(block(paragraph(MESSAGES.disconnect_pending)));
      else if (status.warning) {
        const retry = button("Try again", () => run(view, "Trying again…", async () => {
          status = await send(view, on && !paused ? "sync" : "resume");
          if (on && !paused) status = await send(view, "status");
          if (view.here()) paint();
        }, summary));
        summary.append(block(row(label("Check", "warning"), paragraph(status.warning)), retry));
      }
      const parts = [];
      if (on) {
        parts.push(row(button("Update now", update), button("Check status", check, "ghost")));
        parts.push(phone(), computer());
      } else {
        parts.push(row(button("Check status", check, "ghost")));
        if (status.phone && !pending) parts.push(phone(false));
      }
      const pause = paused || !on ? button("Resume sharing", () => change("resume", "Resuming…"))
        : button("Pause sharing", () => change("pause", "Pausing…"), "ghost");
      const leave = button("Disconnect", () => {
        panel.replaceChildren(confirmBox("Disconnecting removes the connected copies on this computer and forgets both pairings. Your own saves stay where they are. "
          + "First Uoink writes your connected-library edits (shelves, pins, notes and hidden saves) to a file in the Uoink data folder. Uoink can’t import it back yet. "
          + "The other computer keeps its copies until you disconnect there too. Text a phone kept offline stays on that phone until it’s removed there.",
        disconnect, "Disconnect and remove copies", paused ? "Stay paused" : "Keep sharing", leave));
      }, "ghost");
      leave.classList.add("connected-caution");
      if (pending) parts.push(row(leave));
      else parts.push(group("", head("Sharing"), row(pause, leave),
        sub("Pause stops the private reader and updates but keeps every pairing and copy.")));
      if (on) parts.push(serveCheck());
      parts.push(limits());
      body.replaceChildren(...parts);
    }

    function phone(on = true) {
      const section = group("", head("Phone"),
        sub("Read only. The phone can search, read and copy, but it can’t change shelves, notes, pins or hidden saves. It needs Tailscale signed in to the same network."));
      if (status.phone) {
        const remove = button("Remove phone", () => {
          panel.replaceChildren(confirmBox("The phone loses access right away. Text the phone already kept offline stays in its browser until someone removes it there.",
            () => change("revoke_phone", "Removing the phone…", "Phone removed."), "Remove phone access", "Keep phone", remove));
        }, "ghost");
        remove.classList.add("connected-caution");
        if (on) {
          section.append(row(button("Pair a new phone", () => invite("phone")), remove),
            sub("A new phone replaces this one when it connects."));
        } else {
          section.append(row(remove), sub("Resume sharing to pair a new phone."));
        }
      } else {
        section.append(row(button("Pair a phone", () => invite("phone"))));
      }
      return section;
    }

    function computer() {
      const section = group("", head("Other computer"));
      if (status.pending_computer) {
        section.append(sub("Waiting for " + status.computer + " to finish pairing. If the link was interrupted, invite that computer again. The new pairing will replace the unfinished one."),
          row(button("Invite a computer", () => invite("computer"))));
        return section;
      }
      if (status.paired) {
        section.append(sub("Paired with " + status.computer + ". To pair a different computer, disconnect on both computers first."));
        return section;
      }
      section.append(sub("Pair one computer. Make a link on one computer and paste it into Manage devices on the other. Both need sharing turned on."),
        row(button("Invite a computer", () => invite("computer"))));
      const link = field("Link from the other computer", "text", "connectedJoin");
      link.control.spellcheck = false;
      link.control.maxLength = 280;
      link.control.placeholder = "https://computer.network.ts.net:8443/#…";
      link.control.inputMode = "url";
      const agree = flag("Share my saved words with this computer. It can search and read them and change shelves, notes, pins and hidden saves.", "connectedJoinAgree");
      const join = () => {
        const value = link.control.value.trim();
        if (!INVITE.test(value)) {
          view.status("Paste the whole link from the other computer’s Manage devices window.", true);
          link.control.focus();
          return;
        }
        if (!agree.control.checked) {
          view.status("Confirm that you want to share your saved words with this computer first.", true);
          agree.control.focus();
          return;
        }
        run(view, "Pairing with the other computer…", async () => {
          let reply;
          try {
            reply = await send(view, "join", {link: value, confirm: true});
          } catch (error) {
            if (error?.data?.code !== "not_paired") throw error;
            link.control.value = "";
            throw new Error("That link has expired or was already used. Make a new invitation on the other computer.");
          }
          link.control.value = "";
          if (!view.here()) return;
          status = reply;
          paint();
          view.status("Paired. Words start moving on the next update.");
        });
      };
      section.append(group("connected-join", bold("Already have an invitation?"),
        ui.form(join, link.box, agree.box, row(primary("Join")))));
      return section;
    }

    function serveCheck() {
      const details = el("details", "study-disclosure");
      const {command, node} = serveCommand(status.port || PORT);
      const line = el("p");
      line.append("To route ", status.address || "this address", " to this computer, run the command below.", node, " ");
      details.append(el("summary", "", "Tailscale Serve setup"), certificateNotice(), line, copy("Copy command", command, view),
        sub("Uoink never changes your Tailscale settings. If the phone or the other computer can’t connect, run this command again on this computer."));
      return details;
    }

    function limits() {
      const details = el("details", "study-disclosure");
      details.append(el("summary", "", "What works when a device is off"),
        paragraph("When the other computer is asleep, you can still search and read the words it already sent. Its media loads only while it’s awake."),
        paragraph("The phone reads from this computer while it’s awake. Text the phone chose to keep offline stays in that phone’s browser."),
        paragraph("Shelves, notes, pins and hidden saves changed here stay in the connected library. They don’t move the original save on its computer."));
      return details;
    }

    function invite(kind) {
      run(view, "Making a one-time link…", async () => {
        const reply = await send(view, "invite", {kind});
        if (!view.here()) return;
        showInvite(reply);
      });
    }
    function showInvite({link, expires_in: life, kind}) {
      stopInvite();
      if (typeof link !== "string" || !INVITE.test(link)) throw new Error("The invitation link isn’t valid. Make a new one.");
      const isPhone = kind === "phone";
      const box = group("connected-invite study-block");
      const shown = field(isPhone ? "Phone link" : "Computer link", "text", "connectedInvite", link);
      shown.control.readOnly = true;
      shown.control.spellcheck = false;
      const timer = sub("");
      const done = button("Done", () => { stopInvite(); body.querySelector("button")?.focus(); }, "ghost");
      const steps = isPhone
        ? "Read only. Open Tailscale on the phone, then scan this code with the camera and tap Connect this phone."
        : "On the other computer, open Settings > Manage devices, turn on sharing, then paste this link under Other computer.";
      box.append(bold(isPhone ? "Pair a phone" : "Invite a computer"), paragraph(steps));
      if (isPhone) {
        const code = qrCode(link, "QR code that opens the private reader on your phone");
        if (code) box.append(code);
      }
      box.append(shown.box, row(copy(isPhone ? "Copy phone link" : "Copy computer link", link, view), done), timer,
        sub("The link works once. Anyone on your Tailscale network who has it before then can use it, so share it only with your own device."));
      panel.replaceChildren(box);
      const deadline = Date.now() + Math.max(1, Number(life) || 300) * 1000;
      const tick = () => {
        const left = Math.ceil((deadline - Date.now()) / 1000);
        if (left > 0) { timer.textContent = "Expires in " + Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0"); return; }
        clearInterval(inviteTimer);
        inviteTimer = 0;
        panel.replaceChildren(block(paragraph("This invitation expired. Make a new one when the device is ready."),
          button("Done", () => panel.replaceChildren(), "ghost")));
      };
      tick();
      inviteTimer = setInterval(tick, 1000);
      view.reveal(box);
    }

    function change(action, message, done = "") {
      run(view, message, async () => {
        const reply = await send(view, action, {});
        if (!view.here()) return;
        if (action === "revoke_phone" || action === "pause") stopInvite();
        panel.replaceChildren();
        status = reply;
        paint();
        if (done) view.status(done);
      }, summary);
    }
    function disconnect() {
      run(view, "Disconnecting…", async () => {
        let reply;
        try {
          reply = await send(view, "disable", {confirm: true});
        } catch (error) {
          if (!view.here() || aborted(error)) return;
          // Closing the listener precedes archiving and clearing the pairing.
          // A failure can leave the reader paused, or a disconnect in progress.
          stopInvite();
          clearTimeout(pollTimer);
          try {
            await refresh();
          } catch {
            if (!view.here()) return;
            summary.replaceChildren(block(bold("Sharing status unknown")));
            body.replaceChildren(row(button("Check status", check)));
            throw new Error("Uoink lost the connection. Check status before trying again.");
          }
          if (!view.here()) return;
          if (status.disconnecting) throw new Error(MESSAGES.disconnect_pending);
          if (status.paused) throw new Error("Sharing is paused. Check that Uoink has room and permission to write the edit archive, then try disconnecting again.");
          if (!status.configured) {
            view.status("Sharing is off. Check the connected folder for any archived edits.");
            return;
          }
          throw error;
        }
        if (!view.here()) return;
        stopInvite();
        status = reply;
        notice.replaceChildren(block(bold("Disconnected"), paragraph(reply.archive
          ? "Your connected-library edits are saved in connected/" + reply.archive + " in the Uoink data folder."
          : "There were no connected-library edits to keep.")));
        paint();
        view.status("Disconnected.");
      });
    }
    function update() {
      run(view, "Asking for an update…", async () => {
        await send(view, "sync");
        status = await send(view, "status");
        if (!view.here()) return;
        paint();
        poll(0);
      }, summary);
    }
    // Follow one update until it finishes. Stops with the window.
    function poll(count) {
      clearTimeout(pollTimer);
      // The first status can arrive before the worker has picked up the request.
      if ((count > 0 && !status.refreshing) || count > 40 || !view.here()) return;
      pollTimer = setTimeout(async () => {
        try {
          const reply = await send(view, "status");
          if (!view.here() || view.busy) return;
          status = reply;
          paint();
          poll(count + 1);
        } catch { /* The next Check status shows the problem. */ }
      }, 1200);
    }
    function paint() {
      if (status.configured) sharing();
      else setup();
    }
    check();
  });

  register("connected", "Library", "Connected library", (view) => {
    const search = group("");
    const results = group("");
    const reader = group("connected-reader");
    reader.hidden = true;
    view.node.append(search, results, reader);
    let status = {};
    let query = {};
    let offset = 0;
    let ticket = 0;
    let opener = null;
    let readerEnd = () => {};
    view.cleanup.push(() => readerEnd());
    const shelfNames = new Set();
    const where = (device) => device && device === status.device ? "This computer" : "Other computer";
    const content = ui.id("studyContent");

    run(view, "Opening the connected library…", async () => {
      status = await send(view, "status");
      if (!view.here()) return;
      if (!status.configured) {
        const setup = button("Set up devices", () => ui.open("devices", "connected", setup));
        search.replaceChildren(block(bold("Sharing is off"),
          paragraph("Turn on sharing in Settings > Manage devices, then pair a computer or phone. Nothing is shared until you do."), setup));
        return;
      }
      form();
      await find(0);
    }, results);

    function form() {
      const words = field("Words", "search", "connectedWords");
      words.control.maxLength = 300;
      const link = field("Link", "text", "connectedLink");
      link.control.placeholder = "Paste a link to check for a copy";
      link.control.inputMode = "url";
      link.control.spellcheck = false;
      link.control.maxLength = 4096;
      const shelf = field("Shelf", "text", "connectedShelf");
      shelf.control.placeholder = "All shelves";
      shelf.control.maxLength = 64;
      let names = datalist("connectedShelfList", []);
      shelf.control.setAttribute("list", names.id);
      shelf.box.append(names);
      const hidden = flag("Show hidden saves", "connectedHidden");
      const submit = () => {
        const url = link.control.value.trim();
        if (url) {
          let ok = false;
          try { ok = ["http:", "https:"].includes(new URL(url).protocol); } catch { ok = false; }
          if (!ok) {
            view.status("Paste a full link that starts with https://.", true);
            link.control.focus();
            return;
          }
        }
        const terms = words.control.value.trim().split(/\s+/).filter(Boolean);
        if (terms.length > 20) {
          view.status("Use at most 20 search words.", true);
          return;
        }
        query = {query: words.control.value.trim(), url: url || null, shelf: shelf.control.value.trim() || null, hidden: hidden.control.checked};
        run(view, "Searching…", () => find(0), results);
      };
      const lead = [];
      if (status.paused) lead.push(sub("Sharing is paused. You’re searching the copies already on this computer."));
      else if (!status.paired) lead.push(sub("No other computer is paired yet, so this searches this computer’s saves."));
      search.replaceChildren(...lead, ui.form(submit, row(words.box, link.box), row(shelf.box, hidden.box), row(primary("Search"))));
      search.refreshShelves = () => {
        const next = datalist("connectedShelfList", [...shelfNames]);
        names.replaceWith(next);
        names = next;
      };
    }

    async function find(start) {
      const mine = ++ticket;
      const params = {query: query.query || "", hidden: !!query.hidden, limit: PAGE, offset: start};
      if (query.url) params.url = query.url;
      if (query.shelf) params.shelf = query.shelf;
      const reply = await send(view, "search", params);
      if (mine !== ticket || !view.here()) return;
      offset = start;
      showResults(reply);
    }

    function showResults(reply) {
      const items = Array.isArray(reply.items) ? reply.items : [];
      const total = Number(reply.total) || 0;
      const top = [];
      if (query.url) {
        top.push(total ? bold("Already saved · " + num(total)) : bold("Not saved on either computer"));
        top.push(sub(total ? "This link is already in the connected library. Open the copy before saving it again."
          : status.paired ? "Neither computer has a save with this link." : "Only this computer was checked. Pair a computer to check both."));
      } else {
        top.push(bold((total === 1 ? "1 save" : num(total) + " saves") + (query.hidden ? " hidden" : "")));
      }
      const list = group("study-list");
      for (const item of items) {
        for (const name of item.shelves || []) shelfNames.add(name);
        list.append(card(item));
      }
      if (!items.length && !query.url) list.append(sub(query.query ? "No matches. Try fewer words or another shelf." : "Nothing here yet."));
      const nav = group("study-pager");
      if (total > PAGE) {
        const prev = button("Previous", () => run(view, "Loading…", () => find(Math.max(0, offset - PAGE)).then(focusResults), results), "ghost");
        const next = button("Next", () => run(view, "Loading…", () => find(offset + PAGE).then(focusResults), results));
        prev.disabled = offset === 0;
        next.disabled = !reply.has_more;
        nav.append(prev, sub((offset + 1) + "–" + (offset + items.length) + " of " + num(total)), next);
      }
      results.replaceChildren(group("study-result", ...top), list, nav);
      search.refreshShelves?.();
    }
    function focusResults() {
      const target = results.querySelector(".study-list");
      if (!target) return;
      view.reveal(target);
    }

    function card(item) {
      const title = item.title || "Untitled save";
      const box = group("connected-result study-block");
      box.append(row(label(where(item.device)), item.hidden && label("Hidden", "warning"),
        completeness[item.completeness] && label(completeness[item.completeness], "warning")), bold(title),
      sub([item.channel, kindName(item.kind), when(item.saved)].filter(Boolean).join(" · ")));
      if (item.shelves?.length) box.append(sub("Shelves: " + item.shelves.join(", ")));
      if (item.passage?.text) {
        const quote = group("study-passage");
        if (item.passage.start != null) quote.append(el("span", "connected-time", clock(item.passage.start)));
        quote.append(el("blockquote", "", item.passage.text));
        box.append(quote);
      }
      if (item.hidden) {
        const restore = aria(button("Restore", () => run(view, "Restoring…", async () => {
          await send(view, "edit", {item_id: item.item_id, operation: "restore", value: true});
          await find(offset);
          if (view.here()) view.status("Restored. It’s back on both computers and the phone.");
        }, results)), "Restore " + title);
        box.append(row(restore));
      } else {
        const open = aria(button("Read", () => read(item.item_id, open, item.passage?.start)), "Read " + title);
        box.append(row(open));
      }
      return box;
    }

    function read(itemId, from, at) {
      opener = from;
      run(view, "Opening the save…", async () => {
        const mine = ++ticket;
        const doc = await send(view, "read", {item_id: itemId});
        if (mine !== ticket || !view.here()) return;
        showReader(doc, at);
      });
    }

    function back() {
      ++ticket;
      readerEnd();
      reader.replaceChildren();
      reader.hidden = true;
      view.readerTitle("");
      search.hidden = results.hidden = false;
      if (opener?.isConnected) opener.focus();
      else search.querySelector("input")?.focus();
    }

    function showReader(doc, at, focusKey) {
      readerEnd();
      const blobs = new Set();
      const controllers = new Set();
      let loading = false;
      readerEnd = () => {
        for (const control of controllers) control.abort();
        controllers.clear();
        for (const url of blobs) URL.revokeObjectURL(url);
        blobs.clear();
      };
      const title = doc.title || "Untitled save";
      const scroll = focusKey ? content.scrollTop : 0;
      search.hidden = results.hidden = true;
      reader.hidden = false;
      const shortened = view.readerTitle(title);
      const toResults = button("Back to results", back, "ghost");
      const pinned = new Set((doc.pins || []).map((pin) => pin.seconds));
      const keyed = (node, key) => { node.dataset.connectedKey = key; return node; };

      function edit(operation, value, message, key, after) {
        run(view, message, async () => {
          await send(view, "edit", {item_id: doc.item_id, operation, value});
          if (after) return after();
          const fresh = await send(view, "read", {item_id: doc.item_id});
          if (view.here() && !reader.hidden) showReader(fresh, null, key);
        });
      }

      const facts = [where(doc.device), doc.channel, kindName(doc.kind), when(doc.saved)].filter(Boolean).join(" · ");
      const top = group("", row(toResults), shortened && bold(title), sub(facts));
      if (completeness[doc.completeness]) {
        top.append(row(label(completeness[doc.completeness], "warning"),
          doc.missing?.length ? sub("Missing: " + doc.missing.map(nice).join(", ")) : null));
      }
      const hide = keyed(button("Hide from connected library", () => edit("hide", true, "Hiding…", "", async () => {
        back();
        await find(offset);
        if (view.here()) view.status("Hidden from connected search. Updates reach the other devices when they reconnect. A phone can still read its offline copy until it checks that save. Use Show hidden saves to restore it.");
      }), "ghost"), "hide");
      top.append(row(external(sourceAt(doc.url), "Open source"), hide),
        sub("Changes here reach the other computer on its next update. They don’t move the original save."));

      // Shelves.
      const shelves = group("", head("Shelves"));
      const chips = group("connected-chips");
      for (const name of doc.shelves || []) {
        shelfNames.add(name);
        chips.append(group("connected-chip", el("span", "", name),
          keyed(aria(button("Remove", () => edit("remove_shelf", name, "Removing from the shelf…", "shelf-add"), "ghost"), "Remove from " + name), "shelf:" + name)));
      }
      if (!doc.shelves?.length) chips.append(sub("Not on a shelf."));
      const add = field("Add to a shelf", "text", "connectedAddShelf");
      add.control.maxLength = 64;
      const names = datalist("connectedAddShelfList", [...shelfNames]);
      add.control.setAttribute("list", names.id);
      add.box.append(names);
      keyed(add.control, "shelf-add");
      shelves.append(chips, ui.form(() => {
        const name = add.control.value.trim();
        if (!name) { view.status("Enter a shelf name.", true); return; }
        edit("add_shelf", name, "Adding to the shelf…", "shelf-add");
      }, row(add.box, primary("Add"))));

      // Notes.
      const notes = group("", head("Notes"));
      for (const note of doc.notes || []) notes.append(noteBox(note));
      const fresh = field("New note", "textarea", "connectedNewNote");
      fresh.control.maxLength = 16000;
      keyed(fresh.control, "note-new");
      notes.append(fresh.box, row(keyed(button("Add note", () => {
        const text = fresh.control.value;
        if (!text.trim()) { view.status("Write the note first.", true); fresh.control.focus(); return; }
        edit("note", text, "Adding the note…", "note-new");
      }), "note-add")));
      function noteBox(note) {
        const box = group("connected-note study-block");
        const show = () => {
          const editBtn = keyed(button("Edit note", () => {
            const area = field("Edit note text", "textarea", "connectedNote" + note.id, note.text);
            area.control.maxLength = 16000;
            box.replaceChildren(area.box, row(button("Save note", () => {
              if (!area.control.value.trim()) { view.status("A note can’t be empty. Remove it instead.", true); return; }
              edit("change_note", {id: note.id, text: area.control.value}, "Saving the note…", "note-new");
            }), button("Cancel", show, "ghost")));
            area.control.focus();
          }, "ghost"), "note:" + note.id);
          const removeBtn = button("Remove note", () => {
            box.append(confirmBox("Remove this note on both computers?",
              () => edit("remove_note", {id: note.id}, "Removing the note…", "note-new"), "Remove this note", "Keep note", removeBtn));
          }, "ghost");
          box.replaceChildren(paragraph(note.text), row(editBtn, removeBtn));
        };
        show();
        return box;
      }

      // Words: timed lines with copy and pin, or saved text.
      const cues = Array.isArray(doc.cues) ? doc.cues : [];
      const words = group("");
      const credit = (seconds) => [title, seconds != null ? clock(seconds) : "", sourceAt(doc.url, seconds)].filter(Boolean).join(" · ");
      if (cues.length) {
        const all = cues.map((cue) => clock(cue.start) + " " + cue.text).join("\n") + "\n\n" + [title, sourceAt(doc.url)].filter(Boolean).join(" · ");
        words.append(head("Transcript · " + num(cues.length) + (cues.length === 1 ? " line" : " lines")),
          row(copy("Copy timed text", all, view)));
        const startAt = at != null ? Math.max(0, cues.findIndex((cue) => cue.end >= at)) : 0;
        words.append(pages(cues, (cue) => {
          const second = Math.floor(cue.start);
          const time = clock(cue.start);
          const pin = pinned.has(second)
            ? aria(button("Unpin", () => edit("unpin", second, "Removing the pin…", "pin:" + second), "ghost"), "Remove pin at " + clock(second))
            : aria(button("Pin", () => edit("pin", second, "Pinning…", "pin:" + second), "ghost"), "Pin " + clock(second));
          keyed(pin, "pin:" + second);
          return group("connected-cue", el("span", "connected-time", time), paragraph(cue.text),
            row(aria(copy("Copy", cue.text + "\n\n" + credit(cue.start), view), "Copy line at " + time), pin));
        }, LINES, startAt));
      } else if (doc.body) {
        const parts = doc.body.split(/\n{2,}/).filter((part) => part.trim());
        words.append(head("Saved text"), row(copy("Copy text", doc.body + "\n\n" + credit(null), view)),
          pages(parts, (part) => paragraph(part), LINES));
      } else {
        words.append(head("Saved text"), sub("This save has no readable text yet."));
      }

      // Pins.
      const pins = group("", head("Pins"));
      if (doc.pins?.length) {
        const list = group("study-list");
        for (const pin of doc.pins) {
          const line = cues.find((cue) => cue.start <= pin.seconds + 1 && cue.end >= pin.seconds);
          list.append(group("connected-cue", el("span", "connected-time", clock(pin.seconds)),
            paragraph(pin.note || line?.text || "No saved line at this time."),
            row(aria(button("Unpin", () => edit("unpin", pin.seconds, "Removing the pin…", "pin:" + pin.seconds), "ghost"),
              "Remove " + clock(pin.seconds) + " from pins"))));
        }
        pins.append(list);
      } else pins.append(sub(cues.length ? "No pins yet. Choose Pin next to a line." : "Pins need timed lines."));

      // Comments.
      const comments = group("");
      if (doc.comments?.length) {
        const parents = new Set(doc.comments.map((c) => c.id));
        const text = doc.comments.map((c) => (c.parent && parents.has(c.parent) ? "  ↳ " : "") + c.text).join("\n");
        comments.append(head("Comments · " + num(doc.comments.length)), row(copy("Copy comments", text, view)),
          pages(doc.comments, (c) => paragraph((c.parent && parents.has(c.parent) ? "↳ " : "") + c.text), 20));
      }

      // Media, only on request, in bounded pieces, one file at a time.
      const media = group("");
      if (doc.media?.length) {
        media.append(head("Media"), sub("Media stays on the computer that saved it. Uoink loads a file only when you ask, in 256 KB pieces."));
        if (status.paused) media.append(sub("Resume sharing to load media."));
        else if (!status.enabled) media.append(sub("Check the reader in Manage devices to load media."));
        else for (const file of doc.media) media.append(mediaRow(file));
      }
      function mediaRow(file) {
        const box = group("connected-media");
        const name = String(file.label || "File");
        const lower = name.toLowerCase();
        const size = megabytes(file.size);
        const away = file.device !== status.device;
        box.append(sub(name + " · " + size + (away ? " · Saved on the other computer. It must be awake to load this." : "")));
        if (!(file.size > 0) || file.size > MEDIA_LIMIT) {
          box.append(sub("This file is too large to open here. Open it on " + (away ? "the other computer" : "this computer’s saved folder") + "."));
          return box;
        }
        const progress = el("p", "connected-progress");
        progress.setAttribute("role", "status");
        progress.hidden = true;
        const load = button("Load " + lower + " · " + size, start);
        box.append(load, progress);
        async function start() {
          if (loading) { view.status("Wait for the current file, or stop it first.", true); return; }
          loading = true;
          const control = new AbortController();
          controllers.add(control);
          let stopped = false;
          const stop = button("Stop loading", () => { stopped = true; control.abort(); }, "ghost");
          load.replaceWith(stop);
          progress.hidden = false;
          progress.textContent = "Loading " + lower + " · 0%";
          const pieces = [];
          try {
            for (let at = 0; at < file.size;) {
              const part = await ui.call("connected", "media", {item_id: doc.item_id, device: file.device, key: file.key, offset: at}, control.signal);
              if (control.signal.aborted || !view.here()) return;
              const bytes = typeof part.data === "string" ? Uint8Array.from(atob(part.data), (c) => c.charCodeAt(0)) : new Uint8Array();
              if (part.key !== file.key || part.offset !== at || part.size !== file.size || part.mime !== file.mime
                  || !bytes.length || bytes.length > CHUNK || at + bytes.length > file.size) {
                throw new Error("The file changed while loading. Try again.");
              }
              pieces.push(bytes);
              at += bytes.length;
              progress.textContent = "Loading " + lower + " · " + Math.floor(at / file.size * 100) + "%";
            }
            const url = URL.createObjectURL(new Blob(pieces, {type: file.mime}));
            blobs.add(url);
            const tag = file.mime.startsWith("image/") ? "img" : file.mime.startsWith("audio/") ? "audio" : "video";
            const player = el(tag);
            if (tag === "img") player.alt = name;
            else { player.controls = true; player.preload = "metadata"; aria(player, name); }
            player.src = url;
            stop.replaceWith(player);
            progress.hidden = true;
          } catch (error) {
            if (!view.here() || !box.isConnected) return;
            const userStop = stopped || aborted(error);
            stop.replaceWith(load);
            progress.hidden = true;
            if (userStop) {
              load.textContent = "Load " + lower + " · " + size;
              view.status("Stopped. Nothing was kept.");
            } else {
              load.textContent = "Try " + lower + " again";
              view.status(explain(error), true);
            }
            load.focus();
          } finally {
            loading = false;
            controllers.delete(control);
          }
        }
        return box;
      }

      reader.replaceChildren(top, words, pins, shelves, notes, comments, media);
      const target = focusKey && reader.querySelector('[data-connected-key="' + CSS.escape(focusKey) + '"]');
      if (target) {
        content.scrollTop = scroll;
        view.reveal(target, false);
      } else {
        content.scrollTop = 0;
        view.reveal(toResults, false);
      }
    }
  });
})(UoinkStudy);
