# Architecture

The Cloud Lead owns planning, bounded delegation, review and integration.
The Terminal Agent is the Python execution interface. It performs approved
file reads, writes and supported validation commands. The Qwen bridge packages
context and relays task records without authority to approve or execute.

## Assignment flow

1. The lead submits a versioned terminal or cloud assignment.
2. Python validates its schema, paths, commands and provider eligibility.
3. The human reviews the complete assignment in an interactive terminal.
4. Execution checks the approval digest and expiry and acquires the single
   execution lock. Each action records evidence atomically.
5. The lead inspects the persisted results, requests corrections or independent
   verification as needed, and records a review.

The single execution lock also covers cloud consultations. A crashed task stays
running until the operator marks it interrupted with `recover`. Recovery never
replays actions. Create a new assignment after inspecting partial effects.

## Provider routing

Routes require enabled and verified status, the requested role and all required
capabilities. Among eligible routes, the selector ranks operator-maintained
quality, reliability, latency, context, privacy and cost ratings. These are
estimates, not live measurements. A route's `candidate_capabilities` are not
eligible for selection until separately qualified.

Use `--prefer reliability` or another rating to weight a task priority.
`--min-privacy` and `--min-context` filter routes by operator ratings.
Higher cost ratings indicate a less expensive route.

Claude Code supports the Cloud Lead and tool-free specialist consultations.
OpenCode supports a lead profile and read-only specialist profile. Its adapter
attaches only the approved prompt. Provider availability and aliases can change.

## Trust boundary

The approval gate binds the assignment hash to a human terminal interaction.
The model cannot submit an approval field. Paths and command arguments are
validated. Existing files require an expected content hash before writing.
The interface is not an OS sandbox. Processes run as the current user, tests
can execute project code, and a process with the same account can alter local
files or state. Protect the workspace and inspect assignments before approval.

The legacy orchestrator and its records are preserved in the archive. Nothing
in the new execution path imports or invokes it.

## Specialist and integration inventory

`specialists.py` maps specialist roles to required capabilities and
role-specific qualification evidence. The CLI can inspect ranked candidates
without invoking a model. The existing provider probe supplies preliminary
qualification evidence.

`integrations.py` lists optional external candidates and their local
connection status. It performs no external actions.

## The SWARM IDE

The IDE is separate from the supervised command line workflow above. It does not
use or change the protected `scripts/swarm*` approval path, except that it reads
Muse's status and sends it chat requests through `swarm_core/muse.py`.

| File in `scripts/` | Job |
| --- | --- |
| `auto_swarm_ui.py` | Local web server, owner lock, terminal, mission queue |
| `auto_swarm_mission.py` | Orchestrator: plan, delegate, validate, repair, review, deliver, resume |
| `auto_swarm.py` | Model calls, ranking, cooldowns, test runs, shared file safety |
| `auto_swarm_providers.py` | FreeLLMAPI client, routing preferences, request ledger |
| `auto_swarm_accounts.py` | Account records and Windows-encrypted keys |
| `auto_swarm_operator.py`, `.ps1` | Computer actions, permission levels, approvals, audit log |
| `auto_swarm_memory.py` | Project memory |
| `auto_swarm_analytics.py` | Statistics and leaderboard from recorded results |
| `ide_assets/` | The web page |

The Mainlead, specialists and reviewer are model calls. The Orchestrator is
ordinary code: it decides who may write which file, runs the tests itself, limits
repairs and requests, and never accepts a model's claim that tests passed.
A mission has no separate review by default: the lead looks at the result after the
tests. A quick task can ask a second model. The result says when no other AI reviewed it.

State lives in `.auto-swarm/`, which Git ignores.
