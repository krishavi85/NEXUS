/* NEXUS — live local supervisor UI. No simulated task execution. */
(() => {
  "use strict";
  const root = document.getElementById("nexus");
  if (!root || root.dataset.initialized) return;
  root.dataset.initialized = "true";
  const q = id => document.getElementById(id);
  const navButtons = [...root.querySelectorAll("[data-page]")];
  const pages = [...root.querySelectorAll(".screen")];
  const headings = {
    command: "COMMAND CENTER", agents: "AI AGENTS", supervisor: "SUPERVISOR", inspection: "INSPECTION",
    projects: "PROJECTS", security: "SECURITY", settings: "SETTINGS"
  };
  const state = {
    token: null, data: null, selectedProject: "", selectedId: null,
    detail: null, screenshotKey: null, screenshotURL: null,
    timer: null, refreshMs: 6000, busy: false,
    editorExisting: null, reportedError: null, selectedPage: "command",
    evidence: null, evidenceError: null, diagnostics: null, prefsLoaded: false,
    deliveryTask: null
  };
  const frag = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const launchToken = frag.get("token");
  if (launchToken && launchToken.length >= 30) {
    sessionStorage.setItem("nexus_launch_token", launchToken);
    history.replaceState(null, "", window.location.pathname);
  }
  state.token = launchToken || sessionStorage.getItem("nexus_launch_token");
  const text = (id, value) => { q(id).textContent = String(value ?? "—"); };
  const element = (tag, cls, label) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (label !== undefined) node.textContent = String(label);
    return node;
  };

  function announce(message, error = false) {
    const box = q("alert");
    box.hidden = false;
    box.classList.toggle("error", error);
    box.textContent = String(message);
  }

  function clearAlert() {
    q("alert").hidden = true;
  }

  function navigate(page) {
    if (!headings[page]) return;
    state.selectedPage = page;
    navButtons.forEach(button => {
      button.classList.toggle("active", button.dataset.page === page);
      button.setAttribute("aria-current", button.dataset.page === page ? "page" : "false");
    });
    pages.forEach(panel => panel.classList.toggle("active", panel.id === "page-" + page));
    text("pageHeading", headings[page]);
  }

  navButtons.forEach(button => button.addEventListener("click", () => navigate(button.dataset.page)));

  async function request(path, data = undefined) {
    if (!state.token) throw new Error("Local session token missing. Restart NEXUS with the launcher.");
    const headers = { "X-Nexus-Token": state.token };
    const options = { headers, cache: "no-store", credentials: "omit" };
    if (data !== undefined) {
      headers["Content-Type"] = "application/json";
      headers["X-Nexus-Action"] = "owner-intent";
      options.method = "POST";
      options.body = JSON.stringify(data);
    }
    const response = await fetch(path, options);
    if (!response.ok) {
      let message = "Local API returned HTTP " + response.status;
      let fields = null;
      try {
        const payload = await response.json();
        message = payload.error || message;
        fields = payload.fields || null;
      } catch (_) {}
      const failure = new Error(message);
      failure.fields = fields;
      throw failure;
    }
    return response.json();
  }

  function setConnection(online) {
    const chip = q("connectionIndicator");
    chip.textContent = online ? "● LOCAL AUTHENTICATED" : "● DISCONNECTED";
    chip.style.color = online ? "var(--green)" : "var(--red)";
    text("serverStatus", online
      ? "Connected to authenticated 127.0.0.1 Command Center. Real project registry and SQLite state. No external API connection."
      : "Disconnected. Run the NEXUS launcher to open a new authorized local session.");
  }

  function renderProjectsSelect(data) {
    const select = q("projectSelector");
    const list = data.project_names || [];
    const previous = state.selectedProject;
    select.replaceChildren();
    if (!list.length) {
      const empty = element("option", "", "No registered projects");
      empty.value = "";
      select.append(empty);
      state.selectedProject = "";
      q("queueButton").disabled = true;
      return;
    }
    for (const name of list) {
      const opt = element("option", "", name);
      opt.value = name;
      select.append(opt);
    }
    state.selectedProject = list.includes(previous) ? previous : list[0];
    select.value = state.selectedProject;
    q("queueButton").disabled = false;
  }

  function colorState(s) {
    const options = {
      running: "var(--primary)", failed: "var(--red)",
      accepted: "var(--green)", rejected: "var(--red)",
      awaiting_review: "var(--amber)", awaiting_approval: "var(--amber)",
      approved: "var(--primary)"
    };
    return options[s] || "var(--muted)";
  }

  function renderTaskList(data) {
    const tasks = data.tasks || [];
    const container = q("activityList");
    const oldScroll = container.scrollTop;
    container.replaceChildren();
    text("timelineCount", tasks.length + " TASK" + (tasks.length === 1 ? "" : "S"));
    if (!tasks.length) {
      container.append(element("p", "empty", "No missions have been queued yet. Register a trusted project and create your first task."));
      return;
    }
    for (const task of tasks.slice(0, 40)) {
      const button = element("button", "activity-item", "");
      button.type = "button";
      button.setAttribute("aria-label", "Select task #" + task.id + ": " + task.state);
      if (task.id === state.selectedId) button.classList.add("selected");
      const left = element("div", "activity-text");
      left.append(
        element("div", "item-title", "#" + task.id + "  " + task.objective),
        element("div", "item-meta", task.project + " · " +
                task.round_number + "/" + task.max_rounds + " rounds")
      );
      const status = element("div", "item-state", task.state.replaceAll("_", " "));
      status.style.color = colorState(task.state);
      button.append(left, status);
      button.addEventListener("click", () => selectTask(task.id));
      container.append(button);
    }
    container.scrollTop = oldScroll;
  }

  function renderStatus(data) {
    const tasks = data.tasks || [];
    text("metricProjects", data.project_names.length);
    text("metricTasks", Number.isInteger(data.task_total)
      ? data.task_total : tasks.length);
    text("metricReview", Number.isInteger(data.awaiting_owner_total)
      ? data.awaiting_owner_total : tasks.filter(t =>
        t.state === "awaiting_approval" || t.state === "awaiting_review").length);
    const mission = data.worker.running && !data.worker.supervised;
    text("executionStatus", data.worker.supervised ? "SUPERVISOR WORKING" : mission
      ? "CLAUDE EXECUTING" : "MONITORING");
    text("claudeTaskStatus", data.worker.supervised ? "SEE SUPERVISOR PAGE" : mission
      ? "APPROVED TASK ACTIVE" : "NO TASK ACTIVE");
    text("neuralStateText", data.worker.supervised ? "A supervised job is running" : mission
      ? "Real Claude Code worker active, awaiting evidence" : "Real local state / no live ChatGPT session");
    const recovery = String(data.recovery || "");
    text("runtimeNote", data.worker.error
      ? "WORKER ERROR: " + data.worker.error
      : data.worker.stopping
        ? "SHUTTING DOWN: No new commands accepted. A running Claude task is allowed to complete safely."
        : data.worker.supervised
          ? "A supervised job is running; see the Supervisor page. Closing NEXUS waits for it."
        : data.worker.running
          ? "Task #" + data.worker.task_id +
            " is running with explicit owner approval. Closing NEXUS waits for safe task completion; this screen cannot interrupt a Claude call."
          : recovery && !recovery.startsWith("0 interrupted")
            ? "RECOVERY NOTICE: " + recovery
            : "Only explicitly owner-approved tasks may execute. No API charges, pushes or merges occur here.");
    if (data.worker.error && data.worker.error !== state.reportedError) {
      state.reportedError = data.worker.error;
      announce("Worker error: " + data.worker.error, true);
    }
  }

  const stateClass = value => "state-" + String(value).toLowerCase().replaceAll(" ", "-");
  function badge(value) {
    return element("span", "state-badge " + stateClass(value), value);
  }

  // Before any evidence exists, derive only what the task row itself proves.
  function fallbackPipeline(task) {
    const st = task?.state;
    const auth = !task ? "PENDING" : st === "awaiting_approval" ? "AWAITING REVIEW"
      : st === "rejected" ? "FAILED" : "PASSED";
    const running = st === "running";
    const pending = "PENDING";
    return [
      { key: "authorization", label: "Owner authorization", state: auth },
      { key: "engineering", label: "Claude Code engineering", state: running ? "RUNNING"
        : st === "failed" ? "FAILED" : pending },
      { key: "tests", label: "Independent tests", state: pending },
      { key: "inspection", label: "Browser & API inspection", state: pending },
      { key: "review", label: "Review and owner acceptance",
        state: st === "awaiting_review" ? "AWAITING REVIEW" : st === "accepted" ? "PASSED" : pending }
    ];
  }

  function renderPipeline(task, evidence) {
    const steps = evidence?.available ? evidence.pipeline : fallbackPipeline(task);
    const holder = q("pipelineSteps");
    holder.replaceChildren();
    steps.forEach((step, index) => {
      const row = element("div", "pipeline-step");
      row.dataset.state = step.state;
      const label = element("span", "step-label");
      label.append(element("i"), element("span", "",
        String(index + 1).padStart(2, "0") + " / " + step.label));
      row.append(label, badge(step.state));
      if (step.parts) {
        row.title = Object.entries(step.parts).map(([k, v]) => k + ": " + v).join("  ·  ");
      }
      holder.append(row);
    });
  }

  function renderSelectedTask() {
    const detail = state.detail;
    const row = detail?.task;
    const worker = state.data?.worker;
    text("selectedTaskState", row?.state.replaceAll("_", " ").toUpperCase() || "NONE SELECTED");
    q("selectedTaskState").style.color = colorState(row?.state);
    text("selectedTaskSummary", row
      ? "Task #" + row.id + " · " + row.project + "\n" + row.objective +
        "\nRound " + row.round_number + " / " + row.max_rounds +
        (row.verdict ? "\nReviewer verdict: " + row.verdict : "")
      : "Select a recorded task from the activity timeline.");
    q("approveTaskButton").disabled = !row || row.state !== "awaiting_approval" || state.busy;
    q("rejectTaskButton").disabled = !row ||
      !["awaiting_approval", "awaiting_review"].includes(row.state) || state.busy;
    const blockers = state.evidence?.available ? state.evidence.accept_blockers : [];
    q("runTaskButton").disabled = !row || row.state !== "approved" ||
      Boolean(worker?.running) || state.busy;
    q("retryVerifyButton").disabled = !row || !["awaiting_review", "failed"].includes(row.state) ||
      !row.round_number || !state.evidence?.available || Boolean(worker?.running) || state.busy;
    q("openDelivery").disabled = row?.state !== "accepted" || state.busy;
    if (state.deliveryTask !== null && state.deliveryTask !== row?.id) clearDelivery();
    q("acceptTaskButton").disabled = !row || row.state !== "awaiting_review" ||
      row.verdict !== "REVIEW" || state.busy || !state.evidence?.available || blockers.length > 0;
    if (row?.state === "awaiting_review" && blockers.length) {
      q("selectedTaskSummary").textContent += "\nCannot accept: " + blockers.join(" ");
    }

    renderPipeline(row, state.evidence);
    text("pipelineBadge", row?.state?.replaceAll("_", " ").toUpperCase() || "IDLE");
    const pct = row?.state === "accepted" ? 100 :
      row?.max_rounds > 0 ? Math.min(90,
        Math.round(100 * row.round_number / row.max_rounds)) : 0;
    q("progressFill").style.width = pct + "%";
    text("progressLabel", row ? row.round_number + " / " + row.max_rounds : "—");
    text("latestEvent", detail?.events?.length
      ? detail.events[detail.events.length - 1].kind.toUpperCase() + " / " +
        detail.events[detail.events.length - 1].message
      : "SYSTEM / No recorded task events.");
    renderEventStreams(detail?.events || []);
    const report = detail?.report;
    const ev = state.evidence?.available ? state.evidence : null;
    if (ev && ev.tests.commands.length) {
      const ran = ev.tests.commands.filter(c => c.state !== "SKIPPED");
      text("metricTests", ran.filter(c => c.state === "PASSED").length + "/" + ev.tests.commands.length);
      text("metricTestsLabel", "Tests: " + ev.tests.state);
    } else {
      text("metricTests", ev ? ev.tests.state : "—");
      text("metricTestsLabel", ev ? "No test commands executed" : "No task evidence selected");
    }
    renderInspection(report);
    renderEvidence();
  }

  function renderEventStreams(events) {
    for (const id of ["agentEvents", "securityLedger"]) {
      const container = q(id);
      container.replaceChildren();
      if (!events.length) {
        container.append(element("p", "empty", "No recorded events for the selected task."));
      }
      for (const event of events.slice().reverse()) {
        const row = element("div", "event-line");
        const heading = element("div");
        heading.append(element("strong", "", event.kind.toUpperCase()));
        const stamp = element("time", "", event.time || "");
        heading.append(stamp);
        row.append(heading, element("p", "", event.message || "—"));
        container.append(row);
      }
    }
  }

  function allFindings(report) {
    if (!report) return [];
    const quality = (report.quality?.findings || []).map(x => ({ ...x, source: "quality" }));
    const discovery = (report.discovery?.findings || []).map(x => ({ ...x, source: "discovery" }));
    const browser = (report.browser?.assertions || [])
      .filter(x => !x.passed)
      .map(x => ({
        kind: "browser-assertion: " + x.kind, severity: "high",
        path: "configured browser", viewport: "desktop", source: "browser"
      }));
    return [...quality, ...discovery, ...browser];
  }

  function renderInspection(report) {
    text("inspectionTaskTag", state.detail?.task
      ? "TASK #" + state.detail.task.id : "NO TASK SELECTED");
    text("qualityState", report?.quality?.state?.toUpperCase() || "NO REPORT");
    const items = allFindings(report);
    text("qualityIssues", report ? items.length : "—");
    text("qualityRoutes", report ? report.discovery.pages_inspected : "—");
    text("qualityApis", report ? report.quality.api_probes : "—");
    text("verdictTag", report?.review?.verdict || "UNVERIFIED");
    text("inspectionSummary", report
      ? "Round " + report.round + " · Reviewer: " + report.review.reviewer +
        "\nVerdict: " + report.review.verdict +
        "\nReason: " + report.review.reason +
        "\nBrowser: " + report.browser.state + " · HTTP " +
        (report.browser.http_status ?? "not checked") +
        "\nTests: " + report.tests_state + " (" +
        report.tests_passed + "/" + report.tests_total + ")" +
        "\nRoute discovery: " + report.discovery.state +
        "\nQuality: " + report.quality.state +
        "\nAPI probes: " + report.quality.api_probes
      : "No approved task inspection evidence is available yet.");
    const filter = q("findingFilter").value;
    const chosen = items.filter(x =>
      filter === "all" ||
      (filter === "api" && (x.kind.startsWith("api-") ||
        x.kind.includes("resource"))) ||
      (filter === "quality" && x.source === "quality") ||
      (filter === "discovery" && x.source === "discovery"));
    const container = q("findingsList");
    container.replaceChildren();
    if (!report) {
      container.append(element("p", "empty", "Select a task with a saved inspection report."));
    } else if (!chosen.length) {
      container.append(element("p", "empty", items.length
        ? "No findings match this filter."
        : "No reported findings in this inspection. This does not certify the entire application."));
    }
    for (const item of chosen.slice(0, 65)) {
      const card = element("div", "finding");
      const head = element("div", "finding-head");
      head.append(element("strong", "", item.kind.replaceAll("-", " ")));
      head.append(element("span", "severity " + (item.severity || "low"), item.severity || "info"));
      card.append(head);
      card.append(element("p", "", (item.path || "—") +
        " · " + (item.viewport || "—") +
        (item.detail ? " · " + item.detail : "") +
        (item.http_status ? " · HTTP " + item.http_status : "")));
      container.append(card);
    }
    void displayScreenshot(report);
  }

  async function displayScreenshot(report) {
    const img = q("evidenceScreenshot");
    const placeholder = q("screenshotEmpty");
    const row = state.detail?.task;
    const key = row && report?.has_screenshot
      ? row.id + ":" + report.round + ":" + (state.evidence?.verification?.attempts || 0) : null;
    if (key === state.screenshotKey) return;
    state.screenshotKey = key;
    if (state.screenshotURL) {
      URL.revokeObjectURL(state.screenshotURL);
      state.screenshotURL = null;
    }
    img.hidden = true;
    img.removeAttribute("src");
    placeholder.hidden = false;
    if (!key) return;
    try {
      const resp = await fetch("/api/screenshot/" + row.id, {
        cache: "no-store", credentials: "omit",
        headers: { "X-Nexus-Token": state.token }
      });
      if (!resp.ok || !resp.headers.get("Content-Type")?.startsWith("image/png")) {
        throw new Error("Screenshot unavailable");
      }
      const blob = await resp.blob();
      if (blob.size > 5_000_000 || blob.size < 8) throw new Error("Image size invalid");
      if (state.screenshotKey !== key) return;
      state.screenshotURL = URL.createObjectURL(blob);
      img.src = state.screenshotURL;
      img.hidden = false;
      placeholder.hidden = true;
    } catch (_) {
      if (state.screenshotKey === key) {
        placeholder.querySelector("p").textContent =
          "Screenshot evidence exists but could not be loaded.";
      }
    }
  }

  async function selectTask(id) {
    if (!Number.isSafeInteger(id) || id < 1) return;
    state.selectedId = id;
    try {
      const detail = await request("/api/task/" + id);
      let evidence = null, evidenceError = null;
      try {
        evidence = await request("/api/evidence/" + id);
      } catch (error) {
        evidenceError = error.message;
      }
      if (state.selectedId !== id) return;
      state.detail = detail;
      state.evidence = evidence;
      state.evidenceError = evidenceError;
      renderSelectedTask();
      if (state.data) renderTaskList(state.data);
    } catch (error) {
      announce("Unable to load task: " + error.message, true);
    }
  }

  function renderProjectCards(data) {
    const list = q("projectCards");
    list.replaceChildren();
    if (!data.project_names.length) {
      list.append(element("p", "empty", "No trusted workspaces registered. Create one using the form."));
    }
    for (const name of data.project_names) {
      const meta = data.project_flags[name];
      const button = element("button", "project-card");
      button.type = "button";
      button.classList.toggle("selected", name === state.selectedProject);
      button.append(element("div", "project-card-name", "◈  " + name));
      button.append(element("div", "project-card-meta",
        (meta.tests || 0) + " configured tests · " +
        (meta.launch ? "Managed launch" : "No managed launch") +
        " · " + (meta.quality ? "Phase 3 enabled" : "Phase 3 disabled")));
      button.addEventListener("click", () => {
        state.selectedProject = name;
        q("projectSelector").value = name;
        renderProjectCards(state.data);
        renderProjectDetails();
      });
      list.append(button);
    }
    renderProjectDetails();
  }

  function renderProjectDetails() {
    const name = state.selectedProject;
    const flags = state.data?.project_flags?.[name];
    text("projectDetailsTitle", name || "Select a project");
    q("editProjectButton").disabled = !name;
    const box = q("projectDetails");
    box.replaceChildren();
    if (!flags) {
      box.append(element("p", "muted", "Create a trusted local project to begin."));
      return;
    }
    const values = [
      ["Configured test commands", String(flags.tests)],
      ["Managed application launch", flags.launch],
      ["Approved route discovery", flags.discovery],
      ["Advanced Phase 3 quality", flags.quality]
    ];
    const rows = element("div", "project-details-list");
    for (const [label, value] of values) {
      const line = element("div");
      line.append(element("span", "", label));
      const flag = element("strong", value === true ? "yes" : value === false ? "no" : "",
        typeof value === "boolean" ? (value ? "ENABLED" : "DISABLED") : value);
      line.append(flag);
      rows.append(line);
    }
    box.append(rows);
  }

  async function refresh(quiet = true, force = false) {
    if (state.busy && quiet && !force) return;
    try {
      const result = await request("/api/state");
      const previous = state.selectedId;
      state.data = result;
      if (result.errors?.length) announce(result.errors.join(" "), true);
      setConnection(true);
      renderProjectsSelect(result);
      renderStatus(result);
      renderTaskList(result);
      renderProjectCards(result);
      if (previous !== null &&
          result.tasks.some(t => t.id === previous)) {
        await selectTask(previous);
      } else if (result.tasks.length) {
        await selectTask(result.tasks[0].id);
      } else {
        state.selectedId = null;
        state.detail = null;
        renderSelectedTask();
      }
      if (!quiet) announce("Refreshed real local supervisor state.");
    } catch (error) {
      setConnection(false);
      if (!quiet || !state.data) announce(error.message, true);
    }
  }

  async function send(action, payload, success) {
    if (state.busy) return;
    state.busy = true;
    clearAlert();
    renderSelectedTask();
    try {
      const result = await request("/api/" + action, payload);
      await refresh(true, true);
      if (result.task_id) await selectTask(result.task_id);
      announce(success || "Action completed.");
      return result;
    } catch (error) {
      announce(error.message, true);
      return null;
    } finally {
      state.busy = false;
      renderSelectedTask();
    }
  }

  q("projectSelector").addEventListener("change", event => {
    state.selectedProject = event.target.value;
    if (state.data) renderProjectCards(state.data);
  });

  q("refreshButton").addEventListener("click", () => refresh(false));

  q("missionForm").addEventListener("submit", async event => {
    event.preventDefault();
    const objective = q("missionObjective").value.trim();
    if (!state.selectedProject) {
      announce("Register and choose a project first.", true);
      return;
    }
    if (!objective || objective.length > 16000) {
      announce("Mission objective must be 1–16,000 characters.", true);
      return;
    }
    const outcome = await send("queue", {
      project: state.selectedProject, objective
    }, "Mission queued. It will not run until you approve and start it.");
    if (outcome) q("missionObjective").value = "";
  });

  q("approveTaskButton").addEventListener("click", async () => {
    const row = state.detail?.task;
    if (!row || row.state !== "awaiting_approval") return;
    const rounds = Number(q("roundLimit").value);
    if (!Number.isInteger(rounds) || rounds < 1 || rounds > 5) {
      announce("Maximum rounds must be from 1 to 5.", true);
      return;
    }
    if (!confirm("Approve task #" + row.id + " for up to " + rounds +
      " Claude Code development rounds in a Git worktree?\n" +
      "It may launch explicitly registered trusted commands under your Windows account. " +
      "Approval alone does not run them.")) return;
    await send("approve", { id: row.id, rounds },
      "Task #" + row.id + " approved. Start execution separately.");
  });

  q("rejectTaskButton").addEventListener("click", async () => {
    const row = state.detail?.task;
    if (!row || !["awaiting_approval", "awaiting_review"].includes(row.state)) return;
    if (!confirm("Reject task #" + row.id + "? " + (row.state === "awaiting_review"
      ? "The work stays in its isolated worktree; nothing is merged." : "No edits will run."))) return;
    await send("reject", { id: row.id }, "Task rejected.");
  });

  q("runTaskButton").addEventListener("click", async () => {
    const row = state.detail?.task;
    if (!row || row.state !== "approved") return;
    if (!confirm("EXECUTE APPROVED TASK #" + row.id + "?\n\n" +
      "This starts the authenticated Claude Code CLI on your computer, " +
      "edits only its isolated Git worktree, and runs owner-configured " +
      "tests and browser checks. No automatic merge, push or deployment.")) return;
    await send("run", { id: row.id }, "Approved Claude Code execution started.");
  });

  q("retryVerifyButton").addEventListener("click", async () => {
    const row = state.detail?.task;
    if (!row || !row.round_number) return;
    if (!confirm("RETRY VERIFICATION for task #" + row.id + "?\n\n" +
      "Runs the project's current test commands and checks on the existing changes. " +
      "Claude Code is not called. Earlier reports are kept.")) return;
    await send("retry-verification", { id: row.id, authorize: true },
      "Verification started. Claude Code is not called.");
  });

  q("acceptTaskButton").addEventListener("click", async () => {
    const row = state.detail?.task;
    if (!row || row.state !== "awaiting_review" || row.verdict !== "REVIEW") return;
    if (!confirm("Record OWNER ACCEPTANCE for task #" + row.id + "?\n\n" +
      "This records the acceptance state only. No code is merged, pushed, " +
      "published or deployed. Review the inspection results first.")) return;
    await send("accept", { id: row.id },
      "Owner acceptance recorded. No merge or publication occurred.");
  });

  q("findingFilter").addEventListener("change", () => renderInspection(state.detail?.report));
  [...root.querySelectorAll("[data-viewport]")].forEach(button =>
    button.addEventListener("click", () => {
      const choice = button.dataset.viewport;
      [...root.querySelectorAll("[data-viewport]")].forEach(other =>
        other.classList.toggle("active", other === button));
      q("viewportFrame").className = "viewport-frame " + choice;
      text("viewportCaption", "Captured screenshot / " + choice + " display frame");
    }));

  const PATH_STATE = { ok: false };
  function clearFieldErrors() {
    root.querySelectorAll("[data-error-for]").forEach(node => { node.textContent = ""; });
    root.querySelectorAll(".invalid").forEach(node => node.classList.remove("invalid"));
  }
  const FIELD_INPUT = { display_name: "regName", path: "regPath", tests: "regTestsText",
    url: "regURL", browser_checks: "regBrowser", launch: "regLaunch",
    discovery: "regDiscovery", quality: "regQuality" };
  function showFieldErrors(fields) {
    clearFieldErrors();
    let first = null;
    for (const [field, message] of Object.entries(fields || {})) {
      const slot = root.querySelector('[data-error-for="' + field + '"]');
      if (slot) slot.textContent = message;
      const input = q(FIELD_INPUT[field] || "");
      if (input) { input.classList.add("invalid"); first = first || input; }
      if (field.startsWith("consent_")) q("advancedJson").open = true;
    }
    if (first) first.focus();
  }

  function idPreview() {
    const name = q("regName").value.trim();
    if (state.editorExisting) { text("regIdHint", "Internal ID: " + state.editorExisting); return; }
    const id = name.replace(/[^A-Za-z0-9_-]+/g, "-").replace(/^[-_]+|[-_]+$/g, "").slice(0, 49);
    text("regIdHint", name ? "Internal ID (generated): " + (id || "project") : "");
  }
  q("regName").addEventListener("input", idPreview);

  async function checkFolder(path) {
    PATH_STATE.ok = false;
    text("pathOk", "");
    if (!path) return null;
    try {
      const result = await request("/api/validate-folder", { path });
      const slot = root.querySelector('[data-error-for="path"]');
      if (result.errors?.path) {
        slot.textContent = result.errors.path;
        q("regPath").classList.add("invalid");
      } else {
        slot.textContent = "";
        q("regPath").classList.remove("invalid");
        text("pathOk", "✓ Git repository root verified");
        PATH_STATE.ok = true;
        if (!q("regName").value.trim() && result.suggested_name) {
          q("regName").value = result.suggested_name;
          idPreview();
        }
      }
      return result;
    } catch (error) {
      announce("Folder check failed: " + error.message, true);
      return null;
    }
  }
  q("regPath").addEventListener("change", () => void checkFolder(q("regPath").value.trim()));

  q("browseFolder").addEventListener("click", async () => {
    try {
      const result = await request("/api/pick-folder", {});
      if (result.cancelled) return;
      q("regPath").value = result.path;
      await checkFolder(result.path);
    } catch (error) {
      announce(error.message, true);
    }
  });

  function renderValidation(result) {
    const box = q("testsValidation");
    box.replaceChildren();
    if (result.error) { box.append(element("div", "check bad", result.error)); return; }
    if (!result.commands.length) {
      box.append(element("div", "check", "No test commands. Missions cannot be accepted without verification."));
    }
    result.commands.forEach((command, index) => {
      const card = element("div", "check " + (command.ok ? "ok" : "bad"));
      card.append(element("strong", "", (command.ok ? "✓" : "✕") + " Command " + (index + 1)),
        kv([["Executable", command.executable || "not found: " + command.argv[0]],
          ["Arguments", JSON.stringify(command.arguments)], ["Result", command.message]]));
      box.append(card);
    });
  }
  q("validateTests").addEventListener("click", async () => {
    try {
      renderValidation(await request("/api/validate-tests",
        { path: q("regPath").value.trim(), tests_text: q("regTestsText").value }));
    } catch (error) {
      announce("Validation failed: " + error.message, true);
    }
  });
  q("regTestsText").addEventListener("input", () => q("testsValidation").replaceChildren());

  function resetEditorFields() {
    clearFieldErrors();
    q("regName").readOnly = false;
    q("regName").value = "";
    q("regPath").value = "";
    q("regTestsText").value = "";
    q("testsValidation").replaceChildren();
    q("regBrowser").value = "{}";
    q("regURL").value = "";
    q("regLaunch").value = "null";
    q("regDiscovery").value = "null";
    q("regQuality").value = "null";
    q("advancedJson").open = false;
    text("pathOk", "");
    for (const id of ["consentLaunch", "consentDiscovery", "consentQuality", "consentClicks"]) {
      q(id).checked = false;
    }
  }

  function defaultEditor() {
    resetEditorFields();
    state.editorExisting = null;
    text("editorTitle", "Register workspace");
    idPreview();
    q("projectEditor").hidden = false;
    navigate("projects");
    q("regName").focus();
  }

  q("newProjectButton").addEventListener("click", defaultEditor);
  q("closeEditor").addEventListener("click", () => {
    q("projectEditor").hidden = true;
  });

  q("editProjectButton").addEventListener("click", async () => {
    const name = state.selectedProject;
    if (!name) return;
    try {
      const result = await request("/api/project/" + encodeURIComponent(name));
      const config = result.config;
      resetEditorFields();
      state.editorExisting = name;
      text("editorTitle", "Edit configuration / " + (config.display_name || name));
      q("regName").value = config.display_name || name;
      q("regPath").value = config.path;
      q("regTestsText").value = result.tests_text;
      q("regBrowser").value = JSON.stringify(config.browser_checks || {}, null, 2);
      q("regURL").value = config.url || "";
      q("regLaunch").value = JSON.stringify(config.launch ?? null, null, 2);
      q("regDiscovery").value = JSON.stringify(config.discovery ?? null, null, 2);
      q("regQuality").value = JSON.stringify(config.quality ?? null, null, 2);
      idPreview();
      q("projectEditor").hidden = false;
      q("regName").focus();
    } catch (error) {
      announce("Cannot load project configuration: " + error.message, true);
    }
  });

  q("projectForm").addEventListener("submit", async event => {
    event.preventDefault();
    clearFieldErrors();
    const local = {};
    const display = q("regName").value.trim();
    if (!display) local.display_name = "Enter a project name.";
    if (!q("regPath").value.trim()) local.path = "Choose or enter the project folder.";
    const json = {};
    for (const [field, id] of [["browser_checks", "regBrowser"], ["launch", "regLaunch"],
        ["discovery", "regDiscovery"], ["quality", "regQuality"]]) {
      try { json[field] = JSON.parse(q(id).value || "null"); }
      catch (error) { local[field] = "Invalid JSON: " + error.message; q("advancedJson").open = true; }
    }
    if (Object.keys(local).length) { showFieldErrors(local); return; }
    const config = {
      path: q("regPath").value.trim(),
      tests_text: q("regTestsText").value,
      url: q("regURL").value.trim() || null, ...json
    };
    const authorization = {
      launch: q("consentLaunch").checked, discovery: q("consentDiscovery").checked,
      quality: q("consentQuality").checked, clicks: q("consentClicks").checked
    };
    if (!confirm("Save configuration for \"" + display + "\"?\n\n" +
      "Registered tests and launchers may run with your Windows permissions " +
      "after you separately approve and execute development tasks. " +
      "Saving alone does not run a command.")) return;
    const payload = { display_name: display, config, authorization };
    if (state.editorExisting) payload.name = state.editorExisting;
    state.busy = true;
    q("saveProject").disabled = true;
    try {
      const result = await request("/api/register", payload);
      q("projectEditor").hidden = true;
      state.selectedProject = result.name;
      state.busy = false;
      await refresh(true, true);
      navigate("projects");
      announce("Trusted project configuration saved. “" + result.display_name + "” (ID " + result.name +
        ", revision " + result.revision + ")." +
        (result.approvals_revoked.length ? " Approval withdrawn for task #" + result.approvals_revoked.join(", #") +
          "; approve again." : "") +
        (result.warnings ? " Not runnable yet: " + result.warnings : ""), Boolean(result.warnings));
    } catch (error) {
      if (error.fields) showFieldErrors(error.fields); else announce(error.message, true);
    } finally {
      state.busy = false;
      q("saveProject").disabled = false;
    }
  });

  // ----- Evidence report ------------------------------------------------
  const fmtBytes = n => n === null || n === undefined ? "—"
    : n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";
  function table(headers, rows) {
    const wrap = element("div", "table-wrap");
    const t = element("table", "evidence-table");
    const head = element("tr");
    headers.forEach(h => head.append(element("th", "", h)));
    t.append(head);
    rows.forEach(cells => {
      const tr = element("tr");
      cells.forEach(cell => {
        const td = element("td");
        if (cell instanceof Node) td.append(cell); else td.textContent = String(cell ?? "—");
        tr.append(td);
      });
      t.append(tr);
    });
    wrap.append(t);
    return wrap;
  }
  const mono = value => element("span", "mono", value);
  function section(title, ...children) {
    const box = element("section", "evidence-section");
    box.append(element("h3", "", title), ...children);
    return box;
  }
  function details(summary, content) {
    const d = element("details");
    d.append(element("summary", "", summary));
    d.append(element("pre", "", content || "(empty)"));
    return d;
  }
  function kv(pairs) {
    const dl = element("dl", "kv");
    pairs.forEach(([k, v]) => { dl.append(element("dt", "", k), element("dd", "", v ?? "—")); });
    return dl;
  }

  function renderEvidence() {
    const body = q("evidenceBody");
    body.replaceChildren();
    const ev = state.evidence;
    q("exportEvidenceJson").disabled = !ev?.available;
    q("exportEvidenceMd").disabled = !ev?.available;
    if (!state.selectedId) {
      body.append(element("p", "empty", "Select a task to load its evidence report."));
      return;
    }
    if (state.evidenceError) {
      body.append(element("p", "failure-state", "Evidence could not be loaded: " + state.evidenceError));
      return;
    }
    if (!ev) { body.append(element("p", "loading-state", "Loading evidence…")); return; }
    if (!ev.available) {
      body.append(element("p", "empty", ev.reason || "No evidence available."));
      return;
    }
    if (ev.accept_blockers.length) {
      const warn = element("div", "failure-state");
      warn.append(element("strong", "", "Owner acceptance is blocked: "), document.createTextNode(ev.accept_blockers.join(" ")));
      body.append(warn);
    }
    if (ev.files.available && ev.exclusions_total > ev.files.exclusions.length) {
      body.append(element("p", "failure-state", "Showing " + ev.files.exclusions.length + " of " + ev.exclusions_total + " inspection exclusions."));
    }
    if (ev.failure) {
      const box = element("div", "recovery");
      box.append(element("strong", "", ev.failure.title + ". "), document.createTextNode(ev.failure.action));
      body.append(box);
    }
    const counts = ev.tests.counts;
    body.append(section("Verification status", kv([
      ["Verdict", (ev.review.verdict || "none") + (ev.review.reason ? " — " + ev.review.reason : "")],
      ["Tests", counts.passed + " passed · " + counts.failed + " failed · " + counts.skipped + " skipped"],
      ["Latest check", ev.verification.kind === "verification"
        ? "Retry verification " + ev.verification.attempts + " (Claude Code was not called)"
        : "Run as part of engineering round " + ev.round],
      ["Engineering rounds", ev.engineering.used + " used of " + ev.engineering.approved + " approved"],
      ["Verification retries", String(ev.verification.attempts)],
      ["Configuration", ev.configuration?.revision ? "revision " + ev.configuration.revision : "not recorded"]
    ])));
    const strip = element("div", "evidence-strip");
    ev.pipeline.forEach(step => {
      const chip = element("div", "chip");
      chip.append(element("span", "small muted", step.label), badge(step.state));
      strip.append(chip);
    });
    body.append(strip);

    const eng = ev.engineer;
    body.append(section("Claude Code execution", eng.available ? kv([
      ["Result", badge(eng.state).textContent], ["Executable", eng.path],
      ["Version", eng.version], ["Exit code", eng.exit_code],
      ["Duration", eng.duration_seconds + " s"], ["Timed out", eng.timed_out ? "yes" : "no"]
    ]) : element("p", "empty", "No Claude Code execution record exists for this round. (SKIPPED)"),
    ...(eng.available ? [details("Standard output (redacted)", eng.stdout),
      details("Standard error (redacted)", eng.stderr)] : [])));

    const tests = ev.tests;
    const testBox = section("Independent tests");
    testBox.querySelector("h3").append(" ", badge(tests.state));
    if (!tests.commands.length) {
      testBox.append(element("p", "empty", tests.state === "NOT CONFIGURED"
        ? "No test commands are configured for this project. Nothing was verified."
        : "Test commands were configured but none executed."));
    } else {
      testBox.append(table(["Command", "Executable", "State", "Exit", "Cause"], tests.commands.map(c =>
        [mono(JSON.stringify(c.argv)), mono(c.executable || "—"), badge(c.state), c.exit_code,
          c.category ? c.category.replaceAll("_", " ") : "—"])));
      tests.commands.forEach(c => testBox.append(details("Output: " + c.argv.join(" "), c.output)));
    }
    body.append(testBox);

    const insp = ev.pipeline.find(x => x.key === "inspection");
    const inspBox = section("Browser, route and API inspection");
    inspBox.querySelector("h3").append(" ", badge(insp.state));
    inspBox.append(table(["Stage", "State"], Object.entries(insp.parts).map(([k, v]) => [k, badge(v)])));
    if (insp.state === "NOT REQUESTED" || insp.state === "NOT CONFIGURED") {
      inspBox.append(element("p", "empty", "No browser or API inspection ran. This is not a pass."));
    }
    body.append(inspBox);

    const files = ev.files;
    const fileBox = section("File changes");
    if (!files.available) {
      fileBox.append(element("p", "empty", "This round predates the evidence engine; file inventories were not recorded."));
    } else {
      const rows = [];
      const push = (kind, f) => rows.push([element("span", "change-tag change-" + kind, kind.toUpperCase()),
        mono(f.path || (f.from + " → " + f.to)), f.binary ? "binary" : (f.secret ? "secret-like" : "text"),
        fmtBytes(f.bytes), mono(f.sha256 || f.after_sha256 || "—")]);
      files.added.forEach(f => push("added", f));
      files.modified.forEach(f => push("modified", f));
      files.deleted.forEach(f => push("deleted", f));
      files.renamed.forEach(f => push("renamed", f));
      fileBox.append(rows.length
        ? table(["Change", "Path", "Type", "Size", "SHA-256"], rows)
        : element("p", "empty", "No file changes detected in the isolated worktree."));
      files.previews.forEach(p => fileBox.append(details("Preview: " + p.path +
        (p.truncated ? " (truncated)" : ""), p.text ?? ("Not shown: " + p.reason))));
      if (files.git_status) fileBox.append(details("Git status (untracked included)", files.git_status));
    }
    body.append(fileBox);

    if (files.available) {
      const ex = section("Inspection exclusions and failures");
      if (files.exclusions.length) {
        ex.append(table(["Path", "Reason"], files.exclusions.map(e => [mono(e.path), e.reason])));
      }
      files.inspection_failures.forEach(f => ex.append(element("p", "failure-state", f)));
      if (!files.exclusions.length && !files.inspection_failures.length) {
        ex.append(element("p", "empty", "Nothing was excluded or failed inspection."));
      }
      body.append(ex);
    }
  }

  // ----- Delivery: preview, then commit, then merge; each confirmed by the owner -----
  function clearDelivery() {
    state.deliveryTask = null;
    q("deliveryBody").replaceChildren(element("p", "empty", "Available after you accept a verified mission."));
  }

  async function openDelivery(target) {
    const id = state.selectedId;
    if (!id) return;
    try {
      const view = await request("/api/delivery/" + id + (target ? "?target=" + encodeURIComponent(target) : ""));
      if (state.selectedId !== id) return;
      state.deliveryTask = id;
      renderDelivery(view);
    } catch (error) {
      announce("Delivery: " + error.message, true);
    }
  }

  async function deliver(action, payload, question, done) {
    if (!confirm(question)) return;
    state.busy = true;
    try {
      const result = await request("/api/" + action, { ...payload, id: state.deliveryTask, authorize: true });
      announce(done(result), result.verification === "failed");
    } catch (error) {
      announce("Delivery: " + error.message, true);
    } finally {
      state.busy = false;
    }
    await refresh(true, true);
    await openDelivery(payload.target);
  }

  function renderDelivery(view) {
    const body = q("deliveryBody");
    body.replaceChildren(section("Repository", kv([
      ["Folder", view.repository], ["Mission branch", view.branch], ["Checked out now", view.current_branch || "detached"],
      ["Verified report", view.report]])));

    const commitBox = section("1. Review and commit");
    const boxes = [];
    for (const file of view.files) {
      const line = element("label", "delivery-file");
      const check = element("input");
      check.type = "checkbox";
      check.value = file.path;
      check.checked = file.selectable;
      check.disabled = !file.selectable;
      boxes.push(check);
      line.append(check, element("span", "mono", file.kind.toUpperCase() + "  " + file.path +
        (file.ignored ? "  (ignored by .gitignore; not committed)" : "")));
      commitBox.append(line, details("Changes in " + file.path, file.diff));
    }
    if (view.files.length) {
      const label = element("label", "field-label", "Commit message");
      const message = element("textarea");
      message.id = "deliveryMessage";
      label.htmlFor = message.id;
      message.rows = 3;
      message.value = "NEXUS mission " + view.task_id + ": " + (state.detail?.task?.objective || "").split("\n")[0].slice(0, 70);
      const button = element("button", "button primary", "Commit selected files");
      button.type = "button";
      button.id = "deliveryCommit";
      button.addEventListener("click", () => {
        const files = boxes.filter(b => b.checked).map(b => b.value);
        void deliver("delivery-commit", { token: view.commit_token, files, message: message.value },
          "Commit " + files.length + " file(s) on " + view.branch + "?\n\nNothing is merged or pushed.",
          result => "Committed " + result.commit.slice(0, 10) + " on " + view.branch + ".");
      });
      commitBox.append(label, message, button);
    } else {
      commitBox.append(element("p", "empty", view.committed
        ? "Committed as " + view.committed.commit.slice(0, 10) + "."
        : "No uncommitted verified changes."));
    }
    body.append(commitBox);

    const mergeBox = section("2. Merge");
    if (!view.committed) {
      mergeBox.append(element("p", "empty", "Commit the changes first."));
    } else {
      const label = element("label", "field-label", "Target branch");
      const select = element("select");
      select.id = "deliveryTarget";
      label.htmlFor = select.id;
      select.append(new Option("Choose a branch…", ""));
      view.target_branches.forEach(name => select.append(new Option(name, name)));
      select.value = view.merge?.target || "";
      select.addEventListener("change", () => void openDelivery(select.value));
      mergeBox.append(label, select);
      const plan = view.merge;
      if (plan) {
        const problem = plan.problem;
        mergeBox.append(element("p", problem ? "failure-state" : "field-ok", problem ||
          "No conflicts. " + (plan.checked_out ? "The checkout at " + plan.checked_out + " will be updated."
            : "The branch is not checked out; no files on disk change.")));
        const button = element("button", "button accept", "Merge into " + plan.target);
        button.type = "button";
        button.id = "deliveryMerge";
        button.disabled = Boolean(problem);
        button.addEventListener("click", () => void deliver("delivery-merge",
          { token: plan.token, target: plan.target },
          "Merge " + view.branch + " into " + plan.target + "?\n\nThe tests run again on the merged result. Nothing is pushed.",
          result => "Merged into " + result.target + " (" + result.commit.slice(0, 10) +
            "). Post-merge verification: " + result.verification + "."));
        mergeBox.append(button);
      }
    }
    if (view.merged) {
      mergeBox.append(element("p", view.merged.verification === "failed" ? "failure-state" : "field-ok",
        "Last merge: " + view.merged.target + " " + view.merged.commit.slice(0, 10) +
        ", post-merge verification " + view.merged.verification + "."));
    }
    body.append(mergeBox);
  }
  q("openDelivery").addEventListener("click", () => void openDelivery(""));

  function download(name, mime, content) {
    const url = URL.createObjectURL(new Blob(mime.startsWith("text/markdown") ? ["\ufeff", content] : [content], { type: mime }));
    const link = document.createElement("a");
    link.href = url; link.download = name;
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }
  q("exportEvidenceJson").addEventListener("click", () => {
    if (state.evidence?.available) download("nexus-task-" + state.selectedId + "-evidence.json",
      "application/json", JSON.stringify(state.evidence, null, 2));
  });
  q("exportEvidenceMd").addEventListener("click", () => {
    const ev = state.evidence;
    if (!ev?.available) return;
    const L = ["# NEXUS evidence — task " + state.selectedId, "",
      "## Pipeline", ...ev.pipeline.map(s => "- " + s.label + ": **" + s.state + "**"), "",
      "## Claude Code", ev.engineer.available ? "Exit " + ev.engineer.exit_code + ", " +
        ev.engineer.duration_seconds + " s, " + (ev.engineer.version || "version unknown") : "No record (SKIPPED)", "",
      "## Verification", "Verdict: " + (ev.review.verdict || "none") + " — " + (ev.review.reason || ""),
      "Engineering rounds: " + ev.engineering.used + " of " + ev.engineering.approved +
        ". Verification retries: " + ev.verification.attempts +
        ". Configuration revision: " + (ev.configuration?.revision || "not recorded"),
      ...(ev.failure ? [ev.failure.title + ": " + ev.failure.action] : []), "",
      "## Tests: " + ev.tests.state, ...ev.tests.commands.map(c => "- `" + c.argv.join(" ") +
        "` → " + c.state + (c.exit_code === null ? "" : " (exit " + c.exit_code + ")")), "",
      "## Files"];
    const f = ev.files;
    f.added.forEach(x => L.push("- added `" + x.path + "` " + x.bytes + " B sha256:" + x.sha256));
    f.modified.forEach(x => L.push("- modified `" + x.path + "` sha256:" + x.after_sha256));
    f.deleted.forEach(x => L.push("- deleted `" + x.path + "`"));
    f.renamed.forEach(x => L.push("- renamed `" + x.from + "` → `" + x.to + "`"));
    L.push("", "## Exclusions", ...f.exclusions.map(x => "- `" + x.path + "`: " + x.reason));
    download("nexus-task-" + state.selectedId + "-evidence.md", "text/markdown", L.join("\n"));
  });

  // ----- Diagnostics ------------------------------------------------------
  async function loadDiagnostics() {
    const body = q("diagnosticsBody");
    body.replaceChildren(element("p", "loading-state", "Checking dependencies…"));
    try {
      const d = await request("/api/diagnostics");
      state.diagnostics = d;
      const grid = element("div", "diag-grid");
      const card = (title, node) => { const c = element("div", "diag-card"); c.append(element("h4", "", title), node); return c; };
      const found = ok => badge(ok ? "PASSED" : "FAILED");
      grid.append(
        card("NEXUS", kv([["Version", d.version], ["Python", d.python + (d.frozen ? " (bundled)" : "")], ["Platform", d.platform]])),
        card("Claude Code", kv([["Found", d.claude.found ? "yes" : "NO"], ["Path", d.claude.path],
          ["Version", d.claude.version], ["Signed in", d.claude.auth.checked ? (d.claude.auth.logged_in ? "yes (" + d.claude.auth.method + ")" : "NO") : "unknown: " + d.claude.auth.error]])),
        card("Git", kv([["Found", d.git.found ? "yes" : "NO"], ["Path", d.git.path], ["Version", d.git.version]])),
        card("WebView2 runtime", kv([["Installed", d.webview2.found ? "yes" : "no / not detected"], ["Version", d.webview2.version]])),
        card("Supervisor", kv([["Inspection", "local deterministic engine"], ["ChatGPT connection", d.supervisor.chatgpt_connected ? "connected" : "none (no live connection)"]])),
        card("Storage locations", kv(Object.entries(d.storage).map(([k, v]) => [k.replaceAll("_", " "), v.path + (v.exists ? "" : "  (not created yet)")]))));
      body.replaceChildren(grid);
    } catch (error) {
      body.replaceChildren(element("p", "failure-state", "Diagnostics failed: " + error.message));
    }
  }
  q("refreshDiagnostics").addEventListener("click", () => void loadDiagnostics());
  navButtons.forEach(b => b.addEventListener("click", () => {
    if (b.dataset.page === "settings") void loadDiagnostics();
  }));

  // ----- Persistent preferences (stored on this computer, not in the browser)
  async function savePrefs(change) {
    try { await request("/api/preferences", change); } catch (error) { announce("Preference not saved: " + error.message, true); }
  }
  function applyAccent(key) {
    const values = { cyan: ["#55e2ee", "85,226,238"], violet: ["#bea3ff", "190,163,255"], gold: ["#f2cf80", "242,207,128"] }[key];
    if (!values) return;
    document.documentElement.style.setProperty("--primary", values[0]);
    document.documentElement.style.setProperty("--primary-rgb", values[1]);
    root.querySelectorAll("[data-accent]").forEach(o => o.classList.toggle("active", o.dataset.accent === key));
  }
  async function loadPrefs() {
    try {
      const prefs = await request("/api/preferences");
      applyAccent(prefs.accent);
      q("motionEnabled").checked = prefs.motion;
      root.classList.toggle("motion-on", prefs.motion);
      state.refreshMs = prefs.refresh_ms;
      q("refreshInterval").value = String(prefs.refresh_ms);
      schedule();
    } catch (_) { /* defaults stay in effect */ }
  }

  const accents = {
    cyan: ["#55e2ee", "85,226,238"],
    violet: ["#bea3ff", "190,163,255"],
    gold: ["#f2cf80", "242,207,128"]
  };
  [...root.querySelectorAll("[data-accent]")].forEach(button =>
    button.addEventListener("click", () => {
      const key = button.dataset.accent;
      const values = accents[key];
      applyAccent(key);
      void savePrefs({ accent: key });
    }));

  q("motionEnabled").addEventListener("change", event => {
    root.classList.toggle("motion-on", event.target.checked);
    void savePrefs({ motion: event.target.checked });
  });

  function schedule() {
    if (state.timer !== null) clearInterval(state.timer);
    state.timer = null;
    if (state.refreshMs >= 1000) {
      state.timer = setInterval(() => {
        if (!document.hidden) void refresh();
      }, state.refreshMs);
    }
  }
  q("refreshInterval").addEventListener("change", event => {
    const amount = Number(event.target.value);
    state.refreshMs = [0, 3000, 6000, 15000].includes(amount) ? amount : 6000;
    schedule();
    void savePrefs({ refresh_ms: state.refreshMs });
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) void refresh();
  });
  window.addEventListener("pagehide", () => {
    if (state.timer !== null) clearInterval(state.timer);
    if (state.screenshotURL) URL.revokeObjectURL(state.screenshotURL);
  });

  // The Supervisor page hands a mission over to the existing review and delivery screen.
  window.addEventListener("nexus:open-mission", event => {
    navigate(event.detail.page);
    void refresh(true, true).then(() => selectTask(event.detail.id));
  });

  root.classList.add("motion-on");
  if (!state.token) {
    setConnection(false);
    announce("Authorization token missing. Start the app with launch-dashboard.ps1 or python supervisor_cli.py gui.", true);
  } else {
    void loadPrefs();
    void refresh();
    schedule();
  }
})();
