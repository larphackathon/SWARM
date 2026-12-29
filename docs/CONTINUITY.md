# Continuity and quota operations

New task records carry a monotonically increasing `record_version`. Saves
compare the loaded version with the current record while holding the same
SQLite writer lock used for task creation. A stale copy raises
`TaskVersionConflict` and leaves the newer record intact. Reload and inspect
the current task before deciding whether to resubmit changes. Legacy records
upgrade on their first successful save. Continuity snapshots reject older
versions, including exports that arrive out of order.

New execution attempts persist an in-flight action marker before performing
each action and bind recorded results to the attempt, plan and action index.
`continuity resume TASK_ID` reports the confirmed prefix and any uncertainty.
A recorded success describes past evidence. Check current file hashes before
continuing. Legacy records remain readable and are labeled unbound. Interrupted
actions are never replayed automatically.

Task saves retain versioned snapshots in the local SQLite continuity ledger under the runtime directory. Existing JSON task records remain authoritative for approvals and execution. A generated `model-handoff-continue.md` is updated after task saves. External edits to that file are preserved and block regeneration until the owner resolves the conflict. The ledger retains prior generated handoffs.

Use `py scripts/swarm.py continuity show TASK_ID` to inspect a snapshot, `continuity resume TASK_ID` to compare recorded file hashes with the workspace, and `continuity handoff TASK_ID --context-tokens 32000` to regenerate a compact brief. Resume never replays actions. Use `continuity import TASK_ID` for older task records. `continuity note TASK_ID FILE` adds bounded operator notes as unverified claims. Use `continuity project FILE` for a project-level checkpoint and `continuity project-show` to read it. The project JSON fields are objective, architecture, active_assignment, completed, outstanding, decisions, constraints, files, evidence and next_action. List fields are arrays of short strings.

The handoff size ceiling uses UTF-8 byte length as a conservative estimate of tokens. Enter the incoming model's usable context size. Additional evidence should be retrieved only as needed.

`py scripts/swarm.py quota status` shows known windows. Use `quota record PROVIDER FILE` with a JSON object containing window and remaining_percent, optionally observed_at, reset_at and hard_limit. These are owner-entered observations. Unknown or stale values are never presented as official readings. A fresh observation at 20% warns, at 10% checkpoints and stops new cloud assignments, and at 5% blocks ordinary work. A hard limit blocks until its recorded reset or replacement evidence. No inference is made during refresh.

Request history is collected for SWARM cloud consultations and structured lead calls. Native interactive sessions and external CLI use are outside this ledger. Cost and token values appear only when returned by an adapter. Claude cost is a provider-reported estimate. Forecasts require comparable observations and remain estimates.

The local dashboard binds to 127.0.0.1. Use `--port` and `--poll-seconds` to adjust its port and resource collection interval. Ctrl+C stops it. Resource collection is cached separately from browser refreshes.

Override quota thresholds with an ignored `config/quota-policy.local.json` containing integer warning, checkpoint, reserve and stale_seconds fields. A fresh warning or lower prepares local handoffs for active cloud tasks.

Assignments may include a dependencies array of task IDs. Execution requires each dependency to have an accepted review. `py scripts/swarm.py rollback TASK_ID` creates a new approval-required restoration proposal for backed-up existing UTF-8 files. Newly created files are never deleted automatically.
