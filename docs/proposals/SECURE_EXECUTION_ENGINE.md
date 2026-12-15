# Proposal — NEXUS Secure Execution Engine (SEE)

Status: **proposal, nothing implemented.** Target: the release after v0.8.0 (suggested v0.9.0).
Purpose: replace "Git worktree isolation + policy" with enforced Windows containment for everything NEXUS
launches on behalf of a task: the Claude Code CLI, project test commands, managed application launchers and
Playwright. Today (v0.8.0) all of these run as the signed-in user; see `docs/SECURITY.md`.

Honesty rule: every mechanism below is labeled **KNOWN** (documented Windows behavior I am confident of) or
**SPIKE** (must be proven by a time-boxed experiment on a real machine before it is relied on or claimed).
No part of SEE may be described as a "sandbox" in the UI until its acceptance tests pass (section 8).

## 1. Threat model (what SEE defends against)
* Prompt-injected or hallucinating model output that writes code/config which later executes (tests, launcher, hooks).
* Malicious or buggy test/launcher code in a registered repository.
* Exfiltration of credentials, browser profiles, SSH keys, other projects, NEXUS' own database/registry.
* Persistence/escape: autoruns, scheduled tasks, child processes that outlive the task.
Out of scope: kernel exploits, a malicious *owner*, other administrators on the machine.

## 2. Building blocks (Windows)
| Layer | Mechanism | Status | Gives |
|---|---|---|---|
| Process-tree containment | Job Object: `KILL_ON_JOB_CLOSE`, `ActiveProcessLimit`, memory/CPU limits, UI restrictions (`JOB_OBJECT_UILIMIT_*`) | KNOWN | no orphans, fork-bomb/memory caps, no clipboard/desktop/global-atom abuse. NEXUS already uses a kill-on-close job for itself |
| Identity | **AppContainer** token (LowBox) with an explicit capability set | KNOWN API (`CreateProcess` + `SECURITY_CAPABILITIES`); compatibility of Node/Python toolchains and the Claude CLI inside it is a **SPIKE** | default-deny file/registry/network; only paths ACL'd to the container SID are reachable |
| Alternative identity | Restricted token (`CreateRestrictedToken`) + Low integrity level | KNOWN | weaker than AppContainer but far more compatible; blocks writes to medium-integrity objects |
| Alternative identity | Dedicated local standard user (`CreateProcessWithLogonW`) | KNOWN; needs password management (DPAPI) | real credential/profile separation; easy to reason about; no access to the owner's profile |
| Filesystem boundary | Per-task ACL grant: worktree = modify, toolchain dirs = read/execute, everything else denied by the identity | KNOWN (`icacls`/SetNamedSecurityInfo) | write confined to the worktree |
| Network | AppContainer without `internetClient` = no network. Egress to Anthropic/loopback only needs either a capability plus an **allow-list proxy** or Windows Filtering Platform rules | proxy design **SPIKE**; WFP needs admin (**system-wide change — requires owner approval**) | blocks exfiltration channels |
| Strongest isolation | Windows Sandbox / Hyper-V VM / WSL2 container | KNOWN but heavy; availability depends on Windows edition/features (**system-wide change**) | full OS boundary; large cost in start-up time and file sharing |

Recommended tiers (the owner picks per project; default = the strongest tier that passes its self-test):
* **Tier 0 (today):** worktree + env scrub + guard. Label: *"Not sandboxed"*.
* **Tier 1:** Job Object limits + restricted/low-integrity token + per-task ACL grant + scrubbed env + separate temp dir.
* **Tier 2:** AppContainer or dedicated user + proxy-only network.
* **Tier 3:** VM/Windows Sandbox (optional, edition-dependent).

## 3. Credential isolation
* Claude Code keeps credentials in the owner's profile. Running it under another identity means a **separate Claude
  login for that identity** (device/browser sign-in once) or a documented config-directory override; whether the CLI
  honors such an override on Windows is a **SPIKE** — verify before design depends on it.
* Never pass owner environment variables to tasks (extend today's name-based scrub to a **default-deny allow-list**:
  `PATH` (sanitized), `SystemRoot`, `TEMP` (task-private), `HOME`-equivalents pointing inside the container).
* NEXUS secrets (session token, DB, registry, backups) get deny ACEs for the task identity.
* Backups/reports: optional DPAPI encryption at rest.

## 4. Pre-execution security policy
A signed-by-owner `policy.json` per project, evaluated **before** every launch and shown in the approval dialog:
```
tier, fs: {write:[worktree], read:[toolchain...]}, network: {mode: none|proxy|loopback, allow:[hosts]},
processes: {max:N, allow_exe:[abs paths]}, env: {allow:[...]}, limits: {cpu%, memory, wall_seconds},
grants: {launcher:true|false, browser_clicks:false...}
```
* Executables must be absolute, resolved, and under non-user-writable roots or the worktree toolchain allow-list.
* Policy hash is stored at approval time and re-checked at `run` (closes the "approval not bound to config" gap).
* Any change in policy invalidates approvals.

## 5. Runner design
`nexus_exec.py` (new) exposes one function `run(spec, policy) -> Result`; **all** subprocess use in NEXUS goes through it
(`ClaudeEngineer.ask`, `execute()`, `ManagedApplication`, Playwright launch). It: builds the identity, applies ACLs,
creates the job, spawns suspended, assigns to job, resumes, streams bounded output, enforces wall time, kills the tree,
removes ACL grants, and returns exit code/duration/violations. Failure to establish a required tier = task refused (fail closed).

## 6. Evidence additions
Per run: tier achieved, identity SID, ACL grants, env keys passed (names only), network mode, job limits hit,
processes spawned/killed, denied-access events if observable. Displayed in the existing evidence panel.

## 7. Milestones
1. **Spike week:** AppContainer vs restricted token vs dedicated user — can Claude CLI, Python, Node, Git and Chromium run? Measure compatibility matrix. Decide tiers on facts.
2. Runner + Job Object + env allow-list + temp isolation (Tier 1 base) behind a feature flag; all subprocess sites migrated; existing 205 tests + acceptance suites unchanged.
3. ACL grants + restricted/low-IL token; escape test suite.
4. Network policy (proxy) — owner approval needed for any WFP/admin component.
5. UI: policy editor, tier badge, honest labels.
6. Independent security review + escape acceptance suite; only then may docs say "sandboxed", and only for the tiers that passed.

## 8. Acceptance tests (must all pass before any "sandbox" claim)
Task process cannot: read a canary file in the owner's profile; write outside its worktree/temp; read NEXUS DB/registry/token;
see owner env canaries; reach a non-allow-listed host/port; survive task end (process tree gone); exceed process/memory limits;
modify `.git`/`.claude` (already guarded) — each tested with real processes, real ACLs, on a clean Windows VM, Windows 10 and 11.

## 9. Risks / open questions
Toolchain compatibility inside restricted identities; Claude CLI under a different identity/login; proxy complexity;
Windows edition differences; performance cost of ACL changes; maintaining two code paths during migration.
Required owner decisions: acceptable tier default; whether to create a dedicated local Windows user (system-wide change);
whether admin-requiring network rules are acceptable.
