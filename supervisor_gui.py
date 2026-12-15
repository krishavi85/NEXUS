"""Tkinter desktop dashboard: projects, approvals, inspection, history and evidence."""
import json
import os
import threading
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from supervisor_core import (REPORTS, Store, encode, inspect, projects_read,
                             projects_write, validate_project)
from supervisor_engine import (accept_task, approve_task, latest_report, ClaudeEngineer, Reviewer, file_for,
                               publish_redacted, run_task)
from supervisor_lock import WorkerLock
from supervisor_export import build_bundle


class Dashboard:
    def __init__(self, root, registry, database):
        self.root = root
        self.registry = Path(registry)
        self.database = Path(database)
        self.store = Store(database)
        self.stop = threading.Event()
        self.worker = None
        self.inspection_running = False
        self.reviewer_choice = tk.StringVar(value="local")
        self.share_screenshots = tk.BooleanVar(value=False)
        root.title("Claude–ChatGPT Bridge • Development Supervisor v0.2")
        root.geometry("1120x760")
        root.minsize(820, 600)
        if os.name == "nt":
            root.state("zoomed")
        root.configure(bg="#111827")
        menu = tk.Menu(root)
        setup_menu = tk.Menu(menu, tearoff=0)
        setup_menu.add_command(label="Enable Windows logon worker", command=self.enable_autostart)
        setup_menu.add_command(label="Disable Windows logon worker", command=self.disable_autostart)
        menu.add_cascade(label="Windows Startup", menu=setup_menu)
        diagnostics_menu = tk.Menu(menu, tearoff=0)
        diagnostics_menu.add_command(label="Live two-round correction test",
                                     command=self.live_multi_round)
        diagnostics_menu.add_command(label="Live browser inspection (Chromium + Claude)",
                                     command=self.live_browser_inspection)
        diagnostics_menu.add_command(
            label="Managed worktree app inspection (stub engineer)",
            command=lambda: self.live_managed_inspection(False))
        diagnostics_menu.add_command(
            label="Managed worktree app inspection (real Claude Code)",
            command=lambda: self.live_managed_inspection(True))
        diagnostics_menu.add_command(
            label="Phase 2 discovery + responsive inspection (stub)",
            command=lambda: self.live_phase2_discovery(False))
        diagnostics_menu.add_command(
            label="Phase 2 discovery + responsive inspection (real Claude)",
            command=lambda: self.live_phase2_discovery(True))
        diagnostics_menu.add_command(
            label="Phase 3 quality + API inspection (stub engineer)",
            command=lambda: self.live_phase3_quality(False))
        diagnostics_menu.add_command(
            label="Phase 3 quality + API inspection (real Claude Code)",
            command=lambda: self.live_phase3_quality(True))
        menu.add_cascade(label="Diagnostics", menu=diagnostics_menu)
        root.config(menu=menu)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", background="#1f2937", foreground="#f9fafb",
                        fieldbackground="#1f2937", rowheight=28)
        style.configure("Treeview.Heading", background="#374151",
                        foreground="#ffffff", font=("Segoe UI", 10, "bold"))
        style.map("Treeview", background=[("selected", "#2563eb")])
        style.configure("TCombobox", fieldbackground="#1f2937")
        self.build()
        self.refresh()
        root.after(2500, self.tick)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def label(self, parent, text, size=10, bold=False):
        font = ("Segoe UI", size, "bold" if bold else "normal")
        return tk.Label(parent, text=text, font=font, fg="#f9fafb",
                        bg="#111827", anchor="w")

    def button(self, parent, text, command, color="#2563eb"):
        return tk.Button(parent, text=text, command=command,
                         fg="white", bg=color, activebackground="#1d4ed8",
                         activeforeground="white", relief="flat", bd=0,
                         font=("Segoe UI", 10, "bold"),
                         cursor="hand2", padx=12, pady=7)

    def build(self):
        heading = tk.Frame(self.root, bg="#111827", padx=18, pady=12)
        heading.pack(fill="x")
        self.label(heading, "DEVELOPMENT SUPERVISOR", 19, True).pack(anchor="w")
        self.label(heading,
                   "Owner approval • isolated Claude Code worktrees • independent evidence • no Codex",
                   10).pack(anchor="w")
        controls = tk.Frame(self.root, bg="#111827", padx=15)
        controls.pack(fill="x")
        self.action_buttons = []
        # Three compact rows avoid horizontal clipping at 820 px / 125% DPI.
        action_rows = (
            (("Register Project", self.register), ("Edit Checks", self.configure_checks),
             ("Inspect", self.inspect_project), ("Queue Task", self.queue)),
            (("Approve", self.approve), ("Reject", self.reject),
             ("Run Approved", self.run_once), ("Start Worker", self.start_worker)),
            (("Stop Polling", self.stop_worker), ("Live Smoke Test", self.live_smoke),
             ("Export Review ZIP", self.export_review)),
        )
        for row in action_rows:
            toolbar = tk.Frame(controls, bg="#111827")
            toolbar.pack(fill="x")
            for title, callback in row:
                button = self.button(toolbar, title, callback)
                button.configure(pady=4, padx=9)
                button.pack(side="left", padx=3, pady=2)
                self.action_buttons.append(button)
        # Pack the footer BEFORE the expanding center pane. Otherwise Tk can
        # allocate the entire client height to the pane and unmap the footer
        # on smaller Windows displays (observed: status_bottom=1).
        self.footer = tk.Frame(self.root, bg="#111827", padx=12, pady=5)
        self.footer.pack(side="bottom", fill="x")
        self.status = self.label(self.footer, "Ready • no background API charges", 10)
        self.status.pack(side="left")
        tk.Checkbutton(self.footer, text="Send screenshots to API",
                       variable=self.share_screenshots, bg="#111827", fg="#ffffff",
                       selectcolor="#374151", activebackground="#111827").pack(side="right")
        tk.Radiobutton(self.footer, text="Local deterministic review",
                       variable=self.reviewer_choice, value="local",
                       bg="#111827", fg="#ffffff", selectcolor="#374151",
                       activebackground="#111827").pack(side="right")
        tk.Radiobutton(self.footer, text="OpenAI API review (paid opt-in)",
                       variable=self.reviewer_choice, value="api",
                       bg="#111827", fg="#ffffff", selectcolor="#374151",
                       activebackground="#111827").pack(side="right")
        self.vertical_panes = tk.PanedWindow(self.root, bg="#111827",
                                             orient=tk.VERTICAL, sashwidth=8,
                                             bd=0, sashrelief="flat")
        self.vertical_panes.pack(side="top", fill="both", expand=True, padx=14, pady=4)
        middle = tk.PanedWindow(self.vertical_panes, bg="#111827",
                                orient=tk.HORIZONTAL, sashwidth=7, bd=0)
        self.vertical_panes.add(middle, minsize=205, stretch="always")
        projects = tk.Frame(middle, bg="#111827")
        middle.add(projects, minsize=240, width=280)
        self.label(projects, "PROJECTS", 12, True).pack(anchor="w")
        self.project_list = tk.Listbox(
            projects, font=("Segoe UI", 12), bg="#1f2937", fg="#f9fafb",
            selectforeground="#fff", selectbackground="#2563eb",
            relief="flat", bd=0, exportselection=False)
        self.project_list.pack(fill="both", expand=True, pady=8)
        self.project_list.bind("<<ListboxSelect>>", lambda _event: self.refresh_details())
        tasks = tk.Frame(middle, bg="#111827")
        middle.add(tasks, minsize=630)
        self.label(tasks, "TASKS AND PROGRESS", 12, True).pack(anchor="w")
        columns = ("id", "project", "state", "rounds", "objective")
        self.task_table = ttk.Treeview(tasks, columns=columns, show="headings",
                                       height=4, selectmode="browse")
        widths = (45, 135, 135, 75, 370)
        for column, width in zip(columns, widths):
            self.task_table.heading(column, text=column.upper())
            self.task_table.column(column, width=width, stretch=column == "objective")
        self.task_table.pack(fill="both", expand=True, pady=8)
        self.task_table.bind("<<TreeviewSelect>>",
                             lambda _event: self.refresh_details())
        tools = tk.Frame(tasks, bg="#111827")
        tools.pack(fill="x")
        for title, callback in [
            ("History", self.history), ("Evidence", self.evidence),
            ("Screenshot", self.show_image), ("Accept", self.accept),
            ("Publish Summary", self.publish),
        ]:
            self.button(tools, title, callback, "#374151").pack(side="left", padx=3)
        bottom = tk.Frame(self.vertical_panes, bg="#111827", padx=8, pady=4)
        self.vertical_panes.add(bottom, minsize=110, stretch="always")
        self.label(bottom, "ACTIVITY / INSPECTION", 12, True).pack(anchor="w")
        self.output = tk.Text(
            bottom, wrap="word", height=4, bg="#030712", fg="#e5e7eb",
            insertbackground="#ffffff", font=("Consolas", 10), relief="flat",
            borderwidth=6)
        self.output.pack(fill="both", expand=True)
        self.output.configure(height=4)
        # Keep references for layout acceptance tests. The sash remains
        # resizable, while the Activity pane has a minimum usable height.
        self.activity_pane = bottom
        self.tasks_pane = middle

    def write(self, message):
        self.output.delete("1.0", "end")
        self.output.insert("end", str(message))

    def selected_project(self):
        selection = self.project_list.curselection()
        if not selection:
            raise ValueError("Select a project first")
        return self.project_list.get(selection[0])

    def selected_task(self):
        selection = self.task_table.selection()
        if not selection:
            raise ValueError("Select a task first")
        return int(selection[0])

    def safe(self, fn):
        try:
            return fn()
        except Exception as err:
            messagebox.showerror("Supervisor", f"{type(err).__name__}: {str(err)[:550]}")
            return None

    def refresh(self):
        current_project = (self.project_list.get(self.project_list.curselection()[0])
                           if self.project_list.curselection() else None)
        projects = projects_read(self.registry)
        self.project_list.delete(0, "end")
        for name in sorted(projects):
            self.project_list.insert("end", name)
        if current_project in projects:
            names = list(sorted(projects))
            self.project_list.selection_set(names.index(current_project))
        selected = self.task_table.selection()
        self.task_table.delete(*self.task_table.get_children())
        for row in self.store.tasks():
            self.task_table.insert("", "end", iid=str(row["id"]),
                                   values=(row["id"], row["project"], row["state"],
                                           str(row["round_number"]) + "/" +
                                           str(row["max_rounds"]),
                                           row["objective"][:85]))
        if selected and self.task_table.exists(selected[0]):
            self.task_table.selection_set(selected[0])

    def refresh_details(self):
        try:
            if self.task_table.selection():
                item = self.store.task(self.selected_task())
                self.write("TASK #" + str(item["id"]) + "\n" + encode(item))
            elif self.project_list.curselection():
                project = self.selected_project()
                self.write(encode(projects_read(self.registry)[project]))
        except Exception:
            pass

    def register(self):
        def operation():
            name = simpledialog.askstring("Project", "Project name (letters/numbers):",
                                          parent=self.root)
            if not name:
                return
            folder = filedialog.askdirectory(parent=self.root, title="Select local project")
            if not folder:
                return
            projects = projects_read(self.registry)
            if name in projects and not messagebox.askyesno(
                    "Replace", "Replace existing project registration?"):
                return
            projects[name] = validate_project(name, folder)
            projects_write(projects, self.registry)
            self.refresh()
            self.write("Registered: " + name + "\n" + folder)
        self.safe(operation)

    def configure_checks(self):
        def operation():
            name = self.selected_project()
            projects = projects_read(self.registry)
            entry = projects[name]
            command_json = simpledialog.askstring(
                "Configured tests",
                "Trusted argv arrays (run as your Windows user; leave [] for none):",
                initialvalue=json.dumps(entry.get("tests", [])), parent=self.root)
            if command_json is None:
                return
            url = simpledialog.askstring(
                "Browser evidence", "Optional local running app URL (blank disables):",
                initialvalue=entry.get("url") or "", parent=self.root)
            if url is None:
                return
            browser_json = simpledialog.askstring(
                "Browser assertions",
                "Trusted checks as JSON. Example: "
                '{"required_selectors":["#app"],'
                '"click_checks":[{"selector":"#action","expect_text":"Done"}],'
                '"no_overlap":[["#header","#content"]],"in_viewport":["#action"]}. '
                "Only configure safe, idempotent clicks.",
                initialvalue=json.dumps(entry.get("browser_checks") or {
                    "required_selectors": [], "click_checks": [],
                    "no_overlap": [], "in_viewport": [],
                    "allow_clicks": False}),
                parent=self.root)
            if browser_json is None:
                return
            parsed_browser = json.loads(browser_json)
            if parsed_browser.get("click_checks") and not messagebox.askyesno(
                    "Authorize browser interactions?",
                    "Browser click assertions can trigger real actions on the "
                    "running application. Only allow safe and idempotent "
                    "buttons on a trusted localhost app. Grant permission "
                    "to execute these clicks during inspections and "
                    "approved task reviews?",
                    parent=self.root):
                return
            launch_json = simpledialog.askstring(
                "Isolated application startup (optional)",
                "JSON launch profile used ONLY after task approval, in its "
                "isolated Git worktree. Use null to disable. "
                'Example: {"argv":["python","-m","http.server",'
                '"--bind","127.0.0.1"],"port_arg":"","ready_path":"/",'
                '"timeout":20}. This executes trusted project code.',
                initialvalue=json.dumps(entry.get("launch")),
                parent=self.root)
            if launch_json is None:
                return
            launch = json.loads(launch_json)
            if launch is not None and not messagebox.askyesno(
                    "Authorize isolated app execution?",
                    "The supervisor will execute the exact configured "
                    "application command under YOUR Windows account after "
                    "you approve a task. It will choose a loopback port, "
                    "inspect the app served from the isolated worktree, "
                    "and terminate the managed process after inspection. "
                    "No process sandbox is provided. Only authorize trusted "
                    "project launchers. Continue?",
                    parent=self.root):
                return
            discovery_json = simpledialog.askstring(
                "Phase 2 passive route inspection",
                "Optional bounded discovery JSON (null disables). Example: "
                '{"enabled":true,"allowed_paths":["/","/about.html"],'
                '"max_pages":2,"viewports":["desktop","tablet","mobile"],'
                '"screenshots":false}. Only explicitly allowed GET routes '
                "are visited; GET and page JavaScript may still have side "
                "effects on poorly designed apps. No forms/buttons clicked.",
                initialvalue=json.dumps(entry.get("discovery")), parent=self.root)
            if discovery_json is None:
                return
            discovery = json.loads(discovery_json)
            if not isinstance(discovery, (dict, type(None))):
                raise ValueError("Discovery configuration must be JSON object or null")
            if (discovery and discovery.get("enabled") and
                    not messagebox.askyesno(
                        "Authorize passive browser navigation?",
                        "The inspector will visit ONLY owner-listed local "
                        "routes of the managed Git worktree with HTTP GET "
                        "and inspect desktop/tablet/mobile viewports. Scripts "
                        "on those pages still execute as your user/browser. "
                        "Do not allow routes that log out, delete records, "
                        "transfer funds, or perform any action. Proceed?",
                        parent=self.root)):
                return
            quality_json = simpledialog.askstring(
                "Phase 3 advanced quality inspection",
                "Optional Phase 3 JSON (null disables). Requires managed "
                "launch and approved Phase 2 routes. Example: "
                '{"enabled":true,"accessibility":true,"keyboard":true,'
                '"max_load_ms":5000,"api_checks":[],"visual_baselines":[]}. '
                "Additional GET probes can have side effects; never use live "
                "customer data or production endpoints.",
                initialvalue=json.dumps(entry.get("quality")),
                parent=self.root)
            if quality_json is None:
                return
            quality = json.loads(quality_json)
            if not isinstance(quality, (dict, type(None))):
                raise ValueError("Phase 3 quality must be a JSON object or null")
            if quality and quality.get("enabled") and not messagebox.askyesno(
                    "Authorize Phase 3 advanced inspection?",
                    "Phase 3 visits only already-approved disposable pages "
                    "and additionally probes ONLY explicitly listed API paths "
                    "with HTTP GET. It checks a limited accessibility subset, "
                    "TAB focus, timing, first-party resources and optional "
                    "exact PNG baseline hashes. GET and app JavaScript may "
                    "have side effects. No automatic WCAG certification, "
                    "credentialed sessions, form submissions, API uploads, "
                    "or production data. Authorize?",
                    parent=self.root):
                return
            projects[name] = validate_project(
                name, entry["path"], json.loads(command_json), url or None,
                parsed_browser, launch, discovery, quality)
            projects_write(projects, self.registry)
            self.write(
                "Configuration saved. Managed launch: " +
                ("enabled for approved isolated-worktree reviews" if launch
                 else "disabled (browser URL refers to an already running app)") +
                ". Never configure consequential button clicks.")
        self.safe(operation)

    def inspect_project(self):
        def operation():
            if self.inspection_running:
                messagebox.showinfo("Inspection", "An inspection is already running.")
                return
            name = self.selected_project()
            project = projects_read(self.registry)[name]
            execute_tests = messagebox.askyesno(
                "Run configured tests?",
                "Run explicitly configured test commands? They execute real project "
                "code under your Windows account; only use trusted projects.")
            if project.get("browser_checks", {}).get("click_checks"):
                if not messagebox.askyesno(
                        "Perform real browser clicks?",
                        "Configured click assertions will interact with the "
                        "currently running localhost application. They can "
                        "cause side effects, even without a test runner. "
                        "Proceed only if these buttons are harmless and "
                        "idempotent.",
                        parent=self.root):
                    return
            self.inspection_running = True
            self.status.config(text="Inspecting " + name + "...")
            self.write("Inspecting " + name + " in the background. "
                       "The dashboard stays responsive.")
            def complete(message):
                self.inspection_running = False
                self.status.config(text="Inspection finished")
                self.write(message)
            def run():
                try:
                    result = inspect(
                        project["path"],
                        project.get("tests", []) if execute_tests else [],
                        project.get("url"),
                        REPORTS / "manual" / (name + ".png"),
                        browser_checks=project.get("browser_checks"))
                    payload = encode({
                        "files_scanned": result["source"]["file_count"],
                        "notes": result["source"]["notes"][:20],
                        "test_status": result["tests_state"],
                        "tests": result["tests"],
                        "browser": result["browser"]})
                except Exception as err:
                    payload = "Inspection failed: " + type(err).__name__ + ": " + str(err)[:500]
                try:
                    self.root.after(0, lambda message=payload: complete(message))
                except RuntimeError:
                    pass
            threading.Thread(target=run, daemon=True).start()
        self.safe(operation)

    def change_autostart(self, enable):
        if os.name != "nt":
            messagebox.showinfo("Windows startup", "Available only on Windows.")
            return
        script = ("install-autostart.ps1" if enable else "remove-autostart.ps1")
        message = (
            "Enable the local deterministic supervisor at next Windows sign-in? "
            "It processes only owner-approved tasks, never starts ChatGPT Plus, "
            "and does not enable paid API usage."
            if enable else
            "Remove the supervisor's Windows startup registry entry? "
            "It will not delete tasks, project data, or current worker processes."
        )
        if not messagebox.askyesno("Windows startup", message, parent=self.root):
            return
        path = Path(__file__).resolve().parent / "scripts" / script
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "RemoteSigned",
                 "-File", str(path)],
                cwd=str(path.parent.parent), shell=False,
                capture_output=True, text=True, timeout=45)
            message = (result.stdout + "\n" + result.stderr)[-4000:]
            if result.returncode:
                raise RuntimeError("PowerShell startup script failed: " + message)
            self.write(message)
            self.status.config(text=("Logon startup enabled" if enable else
                                     "Logon startup disabled"))
        except Exception as err:
            messagebox.showerror("Windows startup", f"{type(err).__name__}: {err}",
                                 parent=self.root)

    def enable_autostart(self):
        self.change_autostart(True)

    def disable_autostart(self):
        self.change_autostart(False)

    def multiline_objective(self):
        """Owner's full request, rather than a single-line Tk askstring."""
        window = tk.Toplevel(self.root)
        window.title("Queue a bounded development task")
        window.geometry("790x440")
        window.minsize(550, 300)
        window.transient(self.root)
        window.grab_set()
        tk.Label(
            window,
            text="Describe exactly what Claude should implement. Changes require a separate approval.",
            anchor="w", justify="left", wraplength=680).pack(fill="x", padx=15, pady=10)
        editor = tk.Text(window, wrap="word", undo=True, font=("Segoe UI", 11))
        editor.pack(fill="both", expand=True, padx=15, pady=7)
        outcome = {"value": None}
        bar = tk.Frame(window)
        bar.pack(fill="x", padx=15, pady=10)
        def submit():
            content = editor.get("1.0", "end-1c").strip()
            if not content:
                messagebox.showwarning("Task", "Please describe the development objective.",
                                       parent=window)
                return
            if len(content) > 16000:
                messagebox.showwarning("Task", "The objective cannot exceed 16,000 characters.",
                                       parent=window)
                return
            outcome["value"] = content
            window.destroy()
        tk.Button(bar, text="Add to approval queue", command=submit).pack(side="right", padx=5)
        tk.Button(bar, text="Cancel", command=window.destroy).pack(side="right")
        window.bind("<Control-Return>", lambda event: submit())
        editor.focus_set()
        self.root.wait_window(window)
        return outcome["value"]

    def export_review(self):
        def operation():
            task_id = self.selected_task()
            target = filedialog.asksaveasfilename(
                title="Export evidence ZIP for active ChatGPT inspection",
                initialfile=f"bridge-task-{task_id}-review.zip",
                defaultextension=".zip", filetypes=[("ZIP archive", "*.zip")],
                parent=self.root)
            if not target:
                return
            source = messagebox.askyesno(
                "Include source excerpts?",
                "Add code diffs and new file snippets? These may contain private data. "
                "Inspect the ZIP carefully before uploading it.", parent=self.root)
            image = messagebox.askyesno(
                "Include screenshot?",
                "Include the local application screenshot if one was captured? "
                "It may contain sensitive application information.", parent=self.root)
            path = build_bundle(
                self.store, task_id, target, include_diff=source,
                include_screenshot=image)
            self.write(
                "Offline evidence created:\n" + str(path) +
                "\n\nNo network upload occurred. Open and inspect the ZIP before "
                "attaching it to an active ChatGPT conversation.")
        self.safe(operation)

    def live_smoke(self):
        """A deliberate, disposable real-Claude Code acceptance test."""
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("Live smoke", "Stop the background worker first.")
            return
        approved = messagebox.askyesno(
            "Authorize isolated live smoke?",
            "Use your authenticated Claude Code CLI to edit a temporary Git fixture "
            "and run its tests? This does not touch registered production projects, "
            "merge, push or deploy. Claude subscription usage may apply.",
            parent=self.root)
        if not approved:
            return
        script = Path(__file__).resolve().parent / "scripts" / "smoke_live_claude.py"
        self.status.config(text="Live Claude Code acceptance test running")
        self.write("Starting real Claude CLI test in an isolated temporary Git fixture. "
                   "Results will appear here when it finishes.")
        def job():
            try:
                result = subprocess.run(
                    [sys.executable, str(script), "--confirm-live-claude"],
                    cwd=str(script.parent.parent), shell=False, text=True,
                    capture_output=True, encoding="utf-8", errors="replace",
                    timeout=2050)
                output = (result.stdout + "\n" + result.stderr)[-14000:]
                passed = result.returncode == 0 and "LIVE_CLAUDE_BRIDGE_OK" in result.stdout
            except Exception as err:
                output = f"Live smoke failed: {type(err).__name__}: {str(err)[:500]}"
                passed = False
            self.root.after(0, lambda: self.write(output))
            self.root.after(0, lambda: self.status.config(
                text=("Live Claude smoke PASSED" if passed else
                      "Live Claude smoke FAILED; inspect evidence")))
        threading.Thread(target=job, daemon=True).start()

    def live_multi_round(self):
        """Owner-approved two-call Claude Code test with an injected failure."""
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("Live multi-round test",
                                   "Stop the background worker before this test.")
            return
        if getattr(self, "_multiround_running", False):
            messagebox.showinfo("Live multi-round test",
                                "The diagnostic is already running.")
            return
        if not messagebox.askyesno(
            "Authorize two real Claude Code calls?",
            "This runs TWO authenticated Claude Code editing rounds against "
            "a disposable Git fixture. After round one the TEST HARNESS "
            "intentionally corrupts check.py. The deterministic reviewer must "
            "detect a failing test and request a correction. No production "
            "project, GitHub branch, merge, push or deployment is touched. "
            "Claude subscription usage may apply.",
            parent=self.root
        ):
            return
        script = (Path(__file__).resolve().parent / "scripts" /
                  "smoke_multi_round_claude.py")
        self._multiround_running = True
        self.status.config(text="Live multi-round correction diagnostic running")
        self.write(
            "Real-Claude multi-round diagnostic started in a disposable Git "
            "fixture. First failure is deliberately injected AFTER round one. "
            "This is not a paid OpenAI/ChatGPT-model review."
        )

        def job():
            try:
                result = subprocess.run(
                    [sys.executable, str(script), "--confirm-live-claude"],
                    cwd=str(script.parent.parent), shell=False,
                    text=True, capture_output=True, encoding="utf-8",
                    errors="replace", timeout=2100
                )
                output = (result.stdout + "\n" + result.stderr)[-16000:]
                passed = (result.returncode == 0 and
                          '"result": "LIVE_MULTI_ROUND_CORRECTION_OK"' in result.stdout)
            except Exception as exc:
                output = ("Live two-round diagnostic failed: " +
                          type(exc).__name__ + ": " + str(exc)[:500])
                passed = False

            def finish():
                self._multiround_running = False
                self.write(output)
                self.status.config(
                    text="Two-round correction PASSED" if passed
                    else "Two-round correction FAILED; inspect evidence"
                )
            try:
                self.root.after(0, finish)
            except RuntimeError:
                pass

        threading.Thread(target=job, daemon=True).start()

    def live_browser_inspection(self):
        """Explicit owner consent for real Chromium and two Claude editing rounds."""
        if (self.worker and self.worker.is_alive()) or getattr(
                self, "_multiround_running", False):
            messagebox.showwarning(
                "Live browser test", "Stop other supervisor diagnostics first.",
                parent=self.root)
            return
        if getattr(self, "_browser_running", False):
            messagebox.showinfo("Live browser test",
                                "Browser inspection is already running.",
                                parent=self.root)
            return
        if not messagebox.askyesno(
            "Authorize live Chromium and Claude inspection?",
            "This runs real Playwright Chromium against a disposable "
            "127.0.0.1 web application, injects broken buttons, a JavaScript "
            "runtime error and overlapping layout AFTER the first real "
            "Claude Code response, then tests a second Claude Code "
            "correction. Requires installed Playwright Chromium. "
            "No registered apps are modified. Only your Claude "
            "subscription usage applies; no OpenAI API call, merge, "
            "push or deployment is authorized.",
            parent=self.root):
            return
        script = (Path(__file__).resolve().parent / "scripts" /
                  "smoke_browser_inspection.py")
        self._browser_running = True
        self.status.config(text="Live Chromium + Claude browser inspection running")
        self.write("Browser inspection started: isolated web fixture, real Chromium, "
                   "controlled faults and independent review. Evidence stays local.")

        def job():
            try:
                result = subprocess.run(
                    [sys.executable, str(script), "--confirm-live-claude"],
                    cwd=str(script.parent.parent), shell=False, text=True,
                    capture_output=True, encoding="utf-8", errors="replace",
                    timeout=2250)
                output = (result.stdout + "\n" + result.stderr)[-25000:]
                passed = (result.returncode == 0 and
                          '"result": "LIVE_BROWSER_INSPECTION_OK"' in result.stdout)
            except Exception as exc:
                output = ("Browser inspection failed: " +
                          type(exc).__name__ + ": " + str(exc)[:500])
                passed = False

            def finish():
                self._browser_running = False
                self.write(output)
                self.status.config(
                    text=("Real browser inspection PASSED" if passed else
                          "Real browser inspection FAILED; inspect evidence"))
            try:
                self.root.after(0, finish)
            except RuntimeError:
                pass

        threading.Thread(target=job, daemon=True).start()

    def live_managed_inspection(self, real_claude):
        """Consent-gated isolated app startup + dynamic HTTP inspection proof."""
        if self.worker and self.worker.is_alive():
            messagebox.showwarning(
                "Managed app inspection", "Stop the background worker first.",
                parent=self.root)
            return
        if getattr(self, "_managed_inspection_running", False):
            messagebox.showinfo(
                "Managed app inspection", "Diagnostic is already running.",
                parent=self.root)
            return
        if not messagebox.askyesno(
            "Authorize isolated application execution?",
            "Start a disposable Python HTTP web server in an isolated Git "
            "worktree, choose a free loopback port, use real Chromium to "
            "test its UI, and stop the managed process after each round. " +
            ("This will also invoke your authenticated Claude Code CLI TWICE "
             "and use your Claude subscription. " if real_claude
             else "This uses a test-only stub engineer, not Claude Code. ") +
            "No production apps, OpenAI API, push, merge or deployment.",
            parent=self.root):
            return
        script = (Path(__file__).resolve().parent / "scripts" /
                  "smoke_autonomous_inspection.py")
        mode = "--confirm-live-claude" if real_claude else "--worktree-stub"
        self._managed_inspection_running = True
        self.status.config(text="Managed worktree app inspection running")
        self.write("Isolated startup + browser inspection acceptance test. "
                   "Evidence remains in a disposable local folder.")

        def job():
            try:
                result = subprocess.run(
                    [sys.executable, str(script), mode],
                    cwd=str(script.parent.parent), shell=False,
                    text=True, capture_output=True, encoding="utf-8",
                    errors="replace", timeout=2450)
                output = (result.stdout + "\n" + result.stderr)[-26000:]
                expected = ("LIVE_AUTONOMOUS_INSPECTION_OK" if real_claude
                            else "AUTONOMOUS_WORKTREE_STUB_OK")
                passed = (result.returncode == 0 and
                          '"result": "' + expected + '"' in result.stdout)
            except Exception as exc:
                output = ("Managed inspection failed: " +
                          type(exc).__name__ + ": " + str(exc)[:500])
                passed = False

            def finish():
                self._managed_inspection_running = False
                self.write(output)
                self.status.config(
                    text=("Managed worktree inspection PASSED" if passed
                          else "Managed worktree inspection FAILED; inspect evidence"))
            try:
                self.root.after(0, finish)
            except RuntimeError:
                pass

        threading.Thread(target=job, daemon=True).start()

    def live_phase2_discovery(self, real_claude):
        """Explicit owner-authorized, bounded route exploration acceptance."""
        if self.worker and self.worker.is_alive():
            messagebox.showwarning(
                "Phase 2 discovery", "Stop the supervisor worker first.",
                parent=self.root)
            return
        if getattr(self, "_phase2_running", False):
            messagebox.showinfo(
                "Phase 2 discovery", "A Phase 2 test is already running.",
                parent=self.root)
            return
        if not messagebox.askyesno(
            "Authorize Phase 2 route and responsive inspection?",
            "Runs a disposable localhost website from an isolated worktree. "
            "Chromium visits ONLY three pre-approved GET routes and examines "
            "desktop, tablet and mobile viewport layouts, JavaScript "
            "exceptions and HTTP failures. It does not click buttons or "
            "submit forms. App JavaScript may still have side effects. " +
            ("Invokes your authenticated Claude Code account TWICE. "
             if real_claude else
             "Uses a clearly labeled STUB engineer (no Claude). ") +
            "No production app, paid OpenAI API, GitHub push or deployment.",
            parent=self.root):
            return
        script = (Path(__file__).resolve().parent / "scripts" /
                  "smoke_phase2_discovery.py")
        mode = "--confirm-live-claude" if real_claude else "--worktree-stub"
        expected = ("LIVE_PHASE2_DISCOVERY_OK" if real_claude
                    else "PHASE2_DISCOVERY_STUB_OK")
        self._phase2_running = True
        self.status.config(text="Phase 2 discovery and responsive inspection running")
        self.write("Phase 2 acceptance: evidence saved in separate temp fixture.")

        def job():
            try:
                result = subprocess.run(
                    [sys.executable, str(script), mode],
                    cwd=str(script.parent.parent), shell=False,
                    text=True, capture_output=True, encoding="utf-8",
                    errors="replace", timeout=2450)
                output = (result.stdout + "\n" + result.stderr)[-30000:]
                passed = (result.returncode == 0 and
                          '"result": "' + expected + '"' in result.stdout)
            except Exception as exc:
                output = ("Phase 2 acceptance failed: " +
                          type(exc).__name__ + ": " + str(exc)[:500])
                passed = False

            def finish():
                self._phase2_running = False
                self.write(output)
                self.status.config(text=(
                    "Phase 2 discovery PASSED" if passed else
                    "Phase 2 discovery FAILED; check local evidence"))
            try:
                self.root.after(0, finish)
            except RuntimeError:
                pass

        threading.Thread(target=job, daemon=True).start()

    def live_phase3_quality(self, real_claude):
        """Owner-consented Phase 3 accessibility + API correction fixture."""
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("Phase 3 quality",
                                   "Stop the supervisor worker first.",
                                   parent=self.root)
            return
        if getattr(self, "_phase3_running", False):
            messagebox.showinfo("Phase 3 quality", "Test already running.",
                                parent=self.root)
            return
        if not messagebox.askyesno(
            "Authorize Phase 3 disposable quality inspection?",
            "Starts a disposable app on 127.0.0.1 in an isolated worktree, "
            "visits only two approved pages and one owner-approved JSON "
            "health URL, tests accessibility/keyboard/performance/strict PNG "
            "baseline detection, and sends corrections to " +
            ("your authenticated Claude Code CLI twice. "
             if real_claude else
             "a simulated engineer (NO Claude). ") +
            "No logins, transactions, production data, pushes, merges, "
            "deployments, or paid OpenAI API calls. Approve?",
            parent=self.root):
            return
        script = (Path(__file__).resolve().parent / "scripts" /
                  "smoke_phase3_quality.py")
        mode = "--confirm-live-claude" if real_claude else "--worktree-stub"
        expected = ("LIVE_PHASE3_QUALITY_OK" if real_claude
                    else "PHASE3_QUALITY_STUB_OK")
        self._phase3_running = True
        self.status.config(text="Phase 3 disposable quality inspection running")
        self.write("Phase 3 browser/API evidence is stored in its own temp folder.")

        def job():
            try:
                result = subprocess.run(
                    [sys.executable, str(script), mode],
                    cwd=str(script.parent.parent), shell=False,
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=2450)
                output = (result.stdout + "\n" + result.stderr)[-30000:]
                passed = (result.returncode == 0 and
                          '"result": "' + expected + '"' in result.stdout)
            except Exception as exc:
                output = ("Phase 3 quality test failed: " +
                          type(exc).__name__ + ": " + str(exc)[:500])
                passed = False

            def finish():
                self._phase3_running = False
                self.write(output)
                self.status.config(text=(
                    "Phase 3 quality PASSED" if passed
                    else "Phase 3 quality FAILED; inspect evidence"))
            try:
                self.root.after(0, finish)
            except RuntimeError:
                pass

        threading.Thread(target=job, daemon=True).start()

    def queue(self):
        def operation():
            project = self.selected_project()
            objective = self.multiline_objective()
            if not objective:
                return
            task_id = self.store.queue(project, objective)
            self.refresh()
            self.write("Task #" + str(task_id) + " queued. Explicit approval required.")
        self.safe(operation)

    def approve(self):
        def operation():
            task_id = self.selected_task()
            rounds = simpledialog.askinteger(
                "Owner approval", "Maximum number of automatic correction rounds (1–5):",
                parent=self.root, minvalue=1, maxvalue=5, initialvalue=2)
            if rounds is None:
                return
            if not messagebox.askyesno(
                "Authorize Claude editing",
                "Allow Claude Code to edit an isolated git worktree for " +
                str(rounds) + " round(s)? No commit, merge, push or deployment is authorized."):
                return
            approve_task(self.store, task_id, rounds, projects_read(self.registry).get(self.store.task(task_id)["project"]))
            self.refresh()
        self.safe(operation)

    def reject(self):
        self.safe(lambda: (
            self.store.change(self.selected_task(), "awaiting_approval", "rejected"),
            self.refresh()))

    def accept(self):
        def operation():
            task_id = self.selected_task()
            if not messagebox.askyesno(
                    "Accept evidence",
                    "Mark work as reviewed? This will NOT merge or deploy changes."):
                return
            accept_task(self.store, task_id)
            self.refresh()
        self.safe(operation)

    def history(self):
        self.safe(lambda: self.write(encode(self.store.events(self.selected_task()))))

    def evidence(self):
        def operation():
            task = self.store.task(self.selected_task())
            file = latest_report(task["id"], task["round_number"])
            if file is None:
                raise ValueError("No review report has been generated")
            self.write(file.read_text(encoding="utf-8"))
        self.safe(operation)

    def show_image(self):
        def operation():
            task = self.store.task(self.selected_task())
            report = latest_report(task["id"], task["round_number"])
            image = report.with_suffix(".png") if report else None
            if image is None or not image.exists():
                raise ValueError("No screenshot recorded; configure Playwright and a local URL")
            if hasattr(os, "startfile"):
                os.startfile(str(image))
            else:
                panel = tk.Toplevel(self.root)
                panel.title("Captured browser screenshot")
                preview = tk.PhotoImage(file=str(image))
                factor = max(1, (preview.width() + 1000) // 1000)
                preview = preview.subsample(factor)
                canvas = tk.Label(panel, image=preview)
                canvas.image = preview
                canvas.pack()
        self.safe(operation)

    def publish(self):
        def operation():
            number = self.selected_task()
            repo = simpledialog.askstring(
                "Private review mailbox", "Repository OWNER/NAME:",
                parent=self.root)
            if not repo:
                return
            issue = simpledialog.askinteger(
                "Private GitHub issue", "Issue number:", parent=self.root, minvalue=1)
            if not issue:
                return
            if not messagebox.askyesno(
                    "Explicit external upload",
                    "Post a redacted review summary to a PRIVATE GitHub issue? "
                    "No source, full test logs or images will be published."):
                return
            publish_redacted(self.store, number, repo, issue)
            self.write("Published summary. Open the issue in ChatGPT for interactive inspection.")
        self.safe(operation)

    def options(self):
        api = self.reviewer_choice.get() == "api"
        if api:
            if not os.getenv("OPENAI_API_KEY") or not os.getenv("OPENAI_MODEL"):
                raise ValueError("Configure OPENAI_API_KEY and OPENAI_MODEL first")
            if not messagebox.askyesno(
                    "Paid API usage", "This uses the independently billed OpenAI API. Proceed?"):
                raise ValueError("Paid API use not approved")
            if not messagebox.askyesno(
                    "Share private development evidence?",
                    "AI review uploads source diff excerpts, development instructions, "
                    "test output and Claude reports to the OpenAI API. This is separate "
                    "from your ChatGPT Plus subscription. Proceed?"):
                raise ValueError("Private code and test evidence sharing not approved")
        if api and self.share_screenshots.get() and not messagebox.askyesno(
                "Share private UI screenshot?",
                "The optional OpenAI API reviewer will receive any captured local UI "
                "screenshots. This can contain private application data. Proceed?"):
            raise ValueError("Screenshot sharing not approved")
        return Reviewer("api" if api else "local", paid=api,
                        screenshots=api and self.share_screenshots.get(),
                        data_consent=api)

    def do_work(self, continuous):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("Worker", "Worker is already running")
            return
        try:
            reviewer = self.options()
        except ValueError as err:
            messagebox.showwarning("Worker", str(err))
            return
        self.stop.clear()
        def loop():
            db = Store(self.database)
            try:
                with WorkerLock(Path(self.database).parent / 'worker.lock'):
                    db.recover()
                    engineer = ClaudeEngineer()
                    while not self.stop.is_set():
                        projects = projects_read(self.registry)
                        task = next((t for t in reversed(db.tasks())
                                     if t["state"] == "approved"), None)
                        if task:
                            run_task(db, task["id"], projects, engineer, reviewer)
                        if not continuous:
                            break
                        self.stop.wait(10)
            except Exception as err:
                self.root.after(0, lambda message=str(err): self.write(
                    "Worker error: " + message))
            finally:
                db.close()
                self.root.after(0, self.refresh)
                self.root.after(0, lambda: self.status.config(text="Worker stopped"))
        self.worker = threading.Thread(target=loop, daemon=True)
        self.worker.start()
        self.status.config(text="Worker active • approved tasks only")

    def run_once(self):
        self.do_work(False)

    def start_worker(self):
        self.do_work(True)

    def stop_worker(self):
        self.stop.set()
        self.status.config(text="Stop requested • current Claude call is not interrupted")

    def tick(self):
        try:
            self.refresh()
        except tk.TclError:
            return
        finally:
            if self.root.winfo_exists():
                self.root.after(2500, self.tick)

    def close(self):
        self.stop.set()
        self.store.close()
        self.root.destroy()


def run_gui(registry, database):
    root = tk.Tk()
    Dashboard(root, registry, database)
    root.mainloop()
    return 0


if __name__ == "__main__":
    from supervisor_core import DB, REGISTRY
    run_gui(REGISTRY, DB)
