# Autonomous supervisor: design and roadmap

## Intent
The owner gives one high-level objective. A supervisor model plans the work, instructs Claude Code, checks
the evidence NEXUS gathered, asks for corrections and moves to the next phase. The owner copies nothing
between tools.

## Constraints
- Real providers only. No paid API key, no third-party gateway.
- A model's statement is never proof. Failed or missing verification cannot be overruled by any model.
- Nothing is merged, pushed, released or deployed automatically.
- Project content leaves the machine only for projects the owner has allowed it for.

## Approaches
| | Trade-off |
|---|---|
| **A. NEXUS orchestrates; both models are command-line providers** (chosen) | Reuses the worktree, evidence and gate code that already works; NEXUS holds the state, so it survives restarts. No live token streaming from Codex. |
| B. Codex app-server or MCP drives Claude Code directly | Richer streaming, but the model would hold the loop, so gates could be bypassed; app-server is experimental. |
| C. Both models read and write one shared repository channel (the old `bridge.py`) | Little code, but slow, remote-controllable and with no verification. |

## Parts
| Module | Does |
|---|---|
| `nexus_protocol.py` | The one message format between supervisor, engineer, verifier and owner |
| `nexus_memory.py` | Conversations, project knowledge and phases, in the existing database (new tables only) |
| `nexus_codex.py` | Supervisor provider: official `codex` CLI, ChatGPT sign-in, provider forced to OpenAI, read-only, empty working folder |
| `nexus_loop.py` | Plan, phase, engineer, verify, review, correct, next phase, within budgets |

"ChatGPT" here means Codex signed in with ChatGPT; there is no supported programmatic ChatGPT interface
without a paid API.

## Autonomy levels
| Level | Behaviour | Available |
|---|---|---|
| 1 Advisory | The supervisor plans; nothing is changed | yes |
| 2 Supervised | The owner approves each phase before Claude Code runs | yes |
| 3 Semi-autonomous | The owner approves the plan once | only after isolation is accepted |
| 4 Autonomous | Runs to completion within budgets | only after isolation is accepted |

Until the owner accepts an isolation design, levels 3 and 4 are refused by the engine, not only hidden.

## Roadmap
1. Protocol and memory.
2. Codex supervisor provider.
3. Supervised loop and phases (levels 1 and 2).
4. Isolation for test execution, then levels 3 and 4.
5. Live view in the interface.
6. Acceptance run with both real models on a disposable repository.

## Open decision (owner)
How verification is isolated. Claude Code only reads and edits files; the danger is *running* what it wrote,
so only verification needs a sandbox, and no sign-in token needs to go inside it.
- AppContainer: no administrator rights, blocks the owner's files and the network; tests that open a local
  server or browser would not work and stay supervised. Prototyped, not independently reviewed.
- Windows Sandbox: a stronger, separate machine; needs the Windows feature enabled by an administrator,
  and each run is slower.

## What the supervisor may send back

A correction only when a requirement stated for the phase is not met, a test fails, or behaviour that worked
before is now broken, and the supervisor has to name it. Everything else is a suggestion, shown to the owner
with the accepted work. (Changed after two real runs never converged: each round asked for one more edge
case that no requirement mentioned.)
