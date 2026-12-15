# Proposal — NEXUS Live ChatGPT Supervisor

Status: **proposal, nothing implemented. No ChatGPT connection exists in v0.8.0**; the in-app reviewer is the local
deterministic engine and must keep being labeled as such. This document must not be used to imply otherwise.

## 1. What was investigated (sources checked 2026-12-12)
| Path | What the sources say | Fit |
|---|---|---|
| **OpenAI API (API key)** | ChatGPT subscriptions and the API platform are billed separately; ChatGPT Plus does not include API usage ([OpenAI Help: billing for ChatGPT vs API](https://help.openai.com/en/articles/8156019), [Plus API usage](https://help.openai.com/en/articles/8156019-is-api-usage-included-in-chatgpt-plus)). | Cleanest, fully supported programmatic route. **Paid, usage-based → needs your explicit authorization and a spend cap.** |
| **Codex CLI signed in with ChatGPT** | `codex exec` runs non-interactively and reuses saved CLI credentials; "Sign in with ChatGPT" gives subscription access ([Codex auth](https://developers.openai.com/codex/auth), [non-interactive mode](https://developers.openai.com/codex/noninteractive)). | A *supported* way to use a ChatGPT plan from a script. It is the **Codex agent**, not the ChatGPT chat window, and the docs I found do **not** state how plan limits apply to automated runs or whether unattended use is within plan terms — **must be verified before building on it.** Plus-tier eligibility must also be checked. |
| **ChatGPT developer mode / MCP connector** | Custom MCP apps are created in ChatGPT developer mode; per OpenAI Help it is limited to Business and Enterprise/Edu workspaces and admins publish ([Developer mode](https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-connectors), [docs](https://developers.openai.com/api/docs/guides/developer-mode.md)). | Direction is ChatGPT → our MCP server, driven by a human in the ChatGPT UI; not an autonomous loop, and may not be available on your plan. Useful later as a *manual* co-pilot view, not as the supervisor. |
| **Automating the chatgpt.com web UI** (scraping, browser driving, cookie reuse) | I found no supported/permitted route. | **Rejected**: fragile, likely against terms, security risk. NEXUS will not do this. |

Conclusion: two legitimate engines — **A) OpenAI API** (needs paid-API authorization) and **B) Codex CLI with ChatGPT sign-in**
(only after verification spikes). The UI must name the engine truthfully ("Supervisor: OpenAI API · model X" or
"Supervisor: Codex (ChatGPT sign-in)"); the word "ChatGPT" is used only where a ChatGPT-account-backed connection is verified.

## 2. Roles (unchanged separation of powers)
* **Supervisor (LLM):** proposes plan, reviews evidence and diffs, requests corrections. **Cannot** approve, run, accept, commit, push, merge.
* **Claude Code:** implements inside the contained worktree (SEE tier).
* **Deterministic inspection core:** tests, browser/API checks, evidence — remains the ground truth; the LLM sees evidence, never replaces it.
* **Owner:** authorizes each mission and each spend/round budget; sole acceptor.

## 3. Architecture
```
Owner ── approves mission, budget, data-sharing policy
   │
SupervisorProvider (interface)           LocalDeterministicReviewer (existing, always available)
   ├─ OpenAIApiProvider   (Responses/Chat API, key in Credential Manager/DPAPI)
   └─ CodexCliProvider    (codex exec, ChatGPT sign-in, runs inside SEE)
   │
SupervisorSession (SQLite: plan, messages, decisions, usage ledger, context summaries)
   │  structured JSON protocol (versioned schemas)
   ├─ PlanRequest → Plan{steps, acceptance_criteria, risks}
   ├─ ReviewRequest{objective, redacted evidence, diff} → Review{verdict, findings[], correction_instruction}
   └─ CorrectionRequest → handed to ClaudeEngineer ONLY after owner's round budget allows it
```
Rules: provider output is data (schema-validated, size-capped, rendered with `textContent`); a malformed answer = error state, never
a silent pass; the deterministic reviewer's FAIL cannot be overridden by the LLM; LLM "approve" is advisory text only.

## 4. Data protection & consent
Code and evidence leave the machine to the provider. Therefore: per-project opt-in; redaction pass (existing `redact`) plus path/user-name
scrubbing; size budget; "what will be sent" preview for the first call of a mission; allow-list of file types; never send secrets
files, `.env`, databases; full local log of every request/response (redacted) in the task record.

## 5. Cost & usage transparency
Ledger per call (tokens, model, estimated cost, plan-limit notes where the provider reports them); per-mission and monthly caps enforced
**before** each call; running total in the UI; hard stop on cap; API key never logged; separate "usage cost: $0 / plan-limited / paid" badge.

## 6. Diagnostics
Provider panel: configured engine, auth state (key present / signed in), last successful call time, model, rate-limit status,
latency, "Test connection" (one minimal call, disclosed), clear errors (401/429/timeouts), offline behavior = fall back to deterministic reviewer with a visible banner.

## 7. Multi-round supervision & persistent context
Mission loop: plan → (owner approves plan) → Claude round → deterministic inspection → supervisor review → correction request → …
bounded by the existing 1–5 round limit and the spend cap. Context persistence: structured summary per round (not raw transcripts), stored locally;
provider-side state (if any, e.g. conversation IDs) treated as a cache, local DB is the source of truth. Context window budgeting with deterministic truncation rules.

## 8. Testing strategy (no simulated "live" claims)
* Unit/contract tests use a **fake provider explicitly named `FakeProvider`** whose outputs are labeled in evidence; never shown as ChatGPT.
* Live tests are gated behind an owner-provided credential and clearly tagged `LIVE` in reports; skipped otherwise and reported as **skipped**.
* Adversarial tests: provider returns malformed JSON, tries to "approve", includes HTML/script, exceeds size, loops requests → all handled.

## 9. Milestones
1. Verification spikes (no code shipped): Codex CLI unattended use under ChatGPT sign-in (limits, terms, Plus eligibility); API pricing/limits; structured-output reliability.
2. Provider interface + schemas + FakeProvider + UI labeling + ledger + consent flow (no live calls).
3. First live provider behind a feature flag (whichever spike 1 supports and you authorize).
4. Multi-round supervision + persistence + diagnostics.
5. Independent security/privacy review; live acceptance on a disposable repo with real Claude.

## 10. Decisions needed from the owner
1. Authorize **paid OpenAI API** usage (with a monthly cap), or prefer the **Codex-with-ChatGPT-sign-in** route after verification, or both.
2. Which ChatGPT plan you hold (affects Codex/connector eligibility).
3. Data-sharing policy: may source code and diffs be sent to OpenAI for these projects?
4. Sequencing: this proposal and the Secure Execution Engine are independent; recommendation is SEE Tier-1 first (before the supervisor can drive Claude autonomously), then the supervisor.
