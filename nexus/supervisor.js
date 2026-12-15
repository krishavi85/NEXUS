/* The Supervisor page. Shows what /api/supervisor reports; model text is only ever set as text. */
(() => {
  "use strict";
  const q = id => document.getElementById(id);
  const page = q("page-supervisor");
  if (!page) return;
  const token = sessionStorage.getItem("nexus_launch_token");
  const picker = q("projectSelector");
  let view = null, project = "", sending = false, painted = "", trackKey = "", commandKey = "";

  const make = (tag, cls, label) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (label !== undefined) node.textContent = String(label);
    return node;
  };

  async function call(path, data) {
    const headers = { "X-Nexus-Token": token };
    const options = { headers, cache: "no-store", credentials: "omit" };
    if (data !== undefined) {
      headers["Content-Type"] = "application/json";
      headers["X-Nexus-Action"] = "owner-intent";
      options.method = "POST";
      options.body = JSON.stringify(data);
    }
    const response = await fetch(path, options);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "NEXUS returned HTTP " + response.status);
    return payload;
  }

  function fail(message) {
    if (q("svError").textContent === (message || "")) return;     // an alert is announced once, not every refresh
    q("svError").hidden = !message;
    q("svError").textContent = message || "";
  }

  let refused = "";
  async function act(action, data) {
    if (sending) return;
    sending = true;
    refused = "";
    paint(true);
    try {
      await call("/api/" + action, data);
    } catch (error) {
      refused = error.message;
    } finally {
      sending = false;
      await load(true);
    }
  }

  const clock = seconds => Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");

  // Who has the ball, read from the last message that was recorded.
  function holder() {
    const busy = view.busy;
    if (!busy) return view.phases.some(p => !["completed", "waiting"].includes(p.next)) ? "you" : "";
    if (busy.project !== view.project) return "";                 // its messages are not the ones on screen
    if (busy.kind === "plan") return "codex";
    if (busy.kind !== "run") return "";
    const last = view.messages[view.messages.length - 1];
    if (!last || last.recipient === "engineer") return "claude";
    if (last.sender === "engineer") return "chamber";
    return "codex";
  }

  // Readouts come only from what was recorded: the roadmap, the round in the last instruction, the evidence.
  function paintReadouts() {
    const done = view.phases.filter(p => p.state === "completed").length;
    q("svDone").textContent = done + " / " + view.phases.length;
    let round = "None";
    for (const message of view.messages) {
      const found = message.recipient === "engineer" && /ROUND (\d+)\/(\d+)/.exec(message.text);
      if (found) round = found[1] + " of " + found[2];
    }
    q("svRound").textContent = round;
    const last = view.last_tests;
    q("svTests").textContent = last ? last.passed + " of " + last.total + " passed" : "None";
    q("svTests").className = !last ? "" : last.passed < last.total ? "bad" : "good";
    const where = view.tests_ran_in;
    const words = !where.length ? "Nothing yet"
      : where.every(w => w === "not-run") ? "Not run"
      : where.includes("not-run") ? "Not all ran"
      : where.every(w => w === "appcontainer") ? "Container" : "Your account";
    q("svWhere").textContent = words;
    q("svWhere").className = !where.length ? "" : words === "Container" ? "good" : "bad";
  }

  function paintRelay() {
    const who = holder();
    for (const node of page.querySelectorAll(".sv-node")) node.classList.toggle("active", node.dataset.node === who);
    for (const link of page.querySelectorAll(".sv-link")) {
      link.classList.toggle("active", Boolean(view.busy) && link.dataset.link === who);
    }
    const words = {
      codex: view.busy && view.busy.kind === "plan" ? "Codex is planning the roadmap" : "Codex is reviewing",
      claude: "Claude Code is writing", chamber: "Tests are running in the sealed chamber",
      you: "Waiting for you", "": "Idle"
    };
    const status = q("svStatus");
    let line = words[who];
    if (view.busy && view.busy.kind === "mission") line = "An ordinary mission is running";
    else if (view.busy && view.busy.project !== view.project) line = "Working on another project: " + view.busy.project;
    if (!status.firstElementChild) {
      const time = make("span");
      time.setAttribute("aria-hidden", "true");                   // the ticking clock is not read out
      status.replaceChildren(make("span"), time);
    }
    const [said, time] = status.children;
    if (said.textContent !== line) said.textContent = line;
    time.textContent = view.busy ? "  " + clock(view.busy.seconds) : "";
    status.classList.toggle("live", Boolean(view.busy));
  }

  const PHASE_WORDS = {
    completed: "Completed", working: "Running now", waiting: "Waiting for an earlier phase",
    run: "Ready for your approval", review: "Ready for your review", deliver: "Accepted, needs commit and merge",
    close: "No changes to deliver", stuck: "Used all its attempts"
  };

  // Rebuilt only when it changes, so a refresh does not take the keyboard away from what is on it.
  function paintTrack() {
    const track = q("svTrack");
    const key = JSON.stringify([view.project, view.phases]);
    if (key === trackKey) return;
    trackKey = key;
    const open = [...track.querySelectorAll("details")].map(d => d.open);
    track.replaceChildren();
    if (!view.phases.length) {
      track.append(make("li", "sv-empty", "No plan yet."));
      return;
    }
    for (const phase of view.phases) {
      const item = make("li", "sv-phase " + phase.next);
      let note = PHASE_WORDS[phase.next];
      if (phase.next === "run" && phase.state === "correction_required") note = "Not accepted. Can run again";
      if (phase.next === "run" && phase.state === "blocked") note = "Blocked. Can run again";
      if (phase.next === "stuck") note = "Not accepted. No attempts left";
      item.append(make("b", "", phase.title), make("small", "", note));
      const details = make("details");
      details.append(make("summary", "", "What must be true"));
      const list = make("ul");
      for (const line of phase.acceptance) list.append(make("li", "", line));
      details.append(list);
      item.append(details);
      track.append(item);
    }
    track.querySelectorAll("details").forEach((d, i) => { d.open = Boolean(open[i]); });
  }

  function body(message) {
    const parts = document.createDocumentFragment();
    let checks = null;
    if (message.sender === "verifier") {
      try { checks = JSON.parse(message.text); } catch (_) { checks = null; }
    }
    if (checks) {
      parts.append(make("pre", "", checks.reason || ""));
      for (const test of checks.tests || []) {
        const fold = make("details");
        fold.append(make("summary", "", (test.code === 0 ? "Passed: " : "Exit " + test.code + ": ") +
          (test.argv || []).map(a => a.split(/[\\/]/).pop()).join(" ")),
          make("pre", "output", test.output || ""));
        parts.append(fold);
      }
      return parts;
    }
    const lines = message.text.split("\n");
    parts.append(make("pre", "", lines.slice(0, 4).join("\n").slice(0, 420)));
    if (lines.length > 4 || message.text.length > 420) {
      const fold = make("details");
      fold.append(make("summary", "", "Show all of it"), make("pre", "output", message.text));
      parts.append(fold);
    }
    return parts;
  }

  const NAMES = { supervisor: "Codex", engineer: "Claude Code", verifier: "Checks", owner: "you" };

  function paintExchange() {
    const box = q("svExchange");
    const about = view.phases.find(p => p.id === view.shown_phase);
    q("svAbout").textContent = about ? "Exchange: " + about.title : "Exchange";
    const key = JSON.stringify([view.project, view.shown_phase, view.messages.length,
      view.messages.length ? view.messages[view.messages.length - 1].time : ""]);
    if (key === painted) return;                // keep what the owner has opened and scrolled to
    painted = key;
    box.replaceChildren();
    if (!view.messages.length) {
      box.append(make("p", "sv-empty", "What Codex and Claude Code say to each other appears here."));
      return;
    }
    for (const message of view.messages) {
      const card = make("article", "sv-message " + message.sender);
      const head = make("header");
      head.append(make("span", "", NAMES[message.sender] + " to " + NAMES[message.recipient]),
        make("time", "", new Date(message.time).toLocaleTimeString()));
      card.append(head, body(message));
      box.append(card);
    }
    box.scrollTop = box.scrollHeight;
  }

  function button(label, primary, run) {
    const node = make("button", "sv-button" + (primary ? " primary" : ""), label);
    node.type = "button";
    node.disabled = sending || Boolean(view.busy);
    node.addEventListener("click", run);
    return node;
  }

  const openMission = (id, screen) =>
    window.dispatchEvent(new CustomEvent("nexus:open-mission", { detail: { id, page: screen } }));

  function runPhase(phase) {
    if (view.project !== picker.value) return;
    if (!q("svShare").checked) {
      refused = "Tick the box that allows sending this project's files to OpenAI, then run again.";
      paint(true);
      q("svShare").focus();
      return;
    }
    if (!confirm("Approve and run this phase in " + view.project + "?\n\n" + phase.title +
      "\n\nClaude Code edits an isolated Git worktree for up to 3 rounds. Its tests run inside the container. " +
      "Nothing is merged without you.")) return;
    void act("supervise-run", { phase: phase.id, approve: true, share: true, rounds: 3 });
  }

  function paintCommand() {
    const key = JSON.stringify([view.project, view.phases, view.problems, Boolean(view.busy), sending]);
    if (key === commandKey) return;
    commandKey = key;
    const title = q("svNextTitle"), text = q("svNextText"), actions = q("svActions");
    actions.replaceChildren();
    const show = (heading, words) => { title.textContent = heading; text.textContent = words; };
    const closeOwn = phase => actions.append(button("Close on my own review", false, () => {
      if (confirm(phase.objection + "\n\nClose this phase in " + view.project + " on your own review?")) {
        void act("supervise-finish", { phase: phase.id, owner_reviewed: true });
      }
    }));
    if (view.busy) return show("Working", "You can leave this page. It keeps going and shows the result here.");
    const phase = view.phases.find(p => !["completed", "waiting"].includes(p.next));
    if (!view.phases.length) {
      return show("Give a goal to begin", "Codex will propose phases. Nothing is edited until you approve one.");
    }
    if (!phase) return show("All phases are complete", "Give a new goal to plan more work.");
    const keep = " To keep this work: on the Command page press Retry Verification, accept it, then commit, " +
      "merge and close it here on your own review.";
    if (phase.next === "run" || phase.next === "stuck") {
      const said = phase.objection ? "Not accepted: " + phase.objection : "";
      if (phase.next === "stuck") {
        show("\"" + phase.title + "\" has used all its attempts",
          said + (phase.reviewable ? keep : " Plan again with a new goal."));
      } else {
        show("Next: run \"" + phase.title + "\"", view.problems.length
          ? "Fix what is listed above first. Nothing runs outside the container."
          : said ? said + (phase.reviewable ? " Run it again, or keep this work." + keep : "")
          : "Claude Code writes, the chamber tests it, Codex reviews.");
        const run = button("Approve and run phase", true, () => runPhase(phase));
        run.disabled = run.disabled || view.problems.length > 0;
        actions.append(run);
      }
      if (phase.reviewable) actions.append(button("Open the review", false, () => openMission(phase.mission, "command")));
    } else if (phase.next === "review") {
      show("Your review: mission " + phase.mission, "Read the change and the suggestions, then accept or reject it.");
      actions.append(button("Open the review", true, () => openMission(phase.mission, "command")));
    } else if (phase.next === "deliver" || phase.next === "close") {
      const heading = phase.next === "close" ? "Close the phase" : "Commit, merge, then close the phase";
      show(heading, phase.objection || "The next phase builds on what you merged.");
      if (phase.next === "deliver") {
        actions.append(button("Open delivery", true, () => openMission(phase.mission, "inspection")));
      }
      if (phase.own_review) closeOwn(phase);
      else actions.append(button("Close phase", phase.next === "close",
        () => void act("supervise-finish", { phase: phase.id })));
    }
  }

  function paint(force) {
    if (!view) return;
    const seal = q("svSeal");
    const ready = view.problems.length === 0;
    seal.textContent = ready ? "Container ready" : "Container cannot run this project";
    seal.className = "sv-seal " + (ready ? "ok" : "no");
    const list = q("svProblems");
    list.hidden = ready;
    list.replaceChildren(...view.problems.map(line => make("li", "", line)));
    fail(refused || view.error);
    q("svPlan").disabled = sending || Boolean(view.busy);
    paintReadouts();
    paintRelay();
    paintTrack();
    paintExchange();
    paintCommand();
  }

  // Another project is chosen: nothing of the old one may stay usable, consent above all.
  function forget() {
    project = picker.value;
    view = null;
    painted = trackKey = commandKey = refused = "";
    q("svShare").checked = false;
    for (const id of ["svTrack", "svExchange", "svActions", "svProblems"]) q(id).replaceChildren();
    q("svProblems").hidden = true;
    fail("");
    q("svAbout").textContent = "Exchange";
    q("svNextTitle").textContent = project ? "Loading" : "No project selected";
    q("svNextText").textContent = "";
    q("svSeal").textContent = project ? "Checking" : "No project selected";
    q("svSeal").className = "sv-seal";
  }

  let loading = "", again = false;
  async function load(fresh) {
    if (!token) return;
    if (picker.value !== project) forget();
    if (!project) return;
    if (loading === project) {                   // one request at a time; ask again if something just changed
      again = again || Boolean(fresh);
      return;
    }
    const asked = loading = project;
    try {
      const seen = await call("/api/supervisor/" + encodeURIComponent(asked));
      if (asked !== picker.value) return;        // the owner has moved on: this answer is not for the screen
      view = seen;
      paint();
    } catch (error) {
      if (asked === picker.value) fail(error.message);
    } finally {
      if (loading === asked) loading = "";
      if (again) { again = false; void load(); }
    }
  }

  q("svGoalForm").addEventListener("submit", event => {
    event.preventDefault();
    const goal = q("svGoal").value.trim();
    refused = !picker.value ? "Register and choose a project first."
      : !view || view.project !== picker.value ? "Still loading this project. Try again in a moment."
      : !goal ? "Describe the goal first."
      : !q("svShare").checked ? "Tick the box that allows sending this project's files to OpenAI." : "";
    if (refused) return fail(refused);
    if (view.phases.some(p => p.next !== "completed") &&
      !confirm("This project's current roadmap has unfinished phases. A new plan replaces it on this page. Continue?")) {
      return;
    }
    void act("supervise-plan", { project: view.project, goal, share: true });
  });

  picker.addEventListener("change", () => void load());
  document.querySelector('[data-page="supervisor"]').addEventListener("click", () => void load());

  let ticks = 0;
  setInterval(() => {                            // every 2 s while something runs, every 6 s otherwise
    ticks += 1;
    if (document.hidden || !page.classList.contains("active")) return;
    if ((view && view.busy) || !view || ticks % 3 === 0 || picker.value !== project) void load();
  }, 2000);
})();
