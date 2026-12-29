# Provider observations and supervised failover

The dashboard summarizes locally recorded request outcomes. An observed healthy
state describes recent recorded results, not a live availability check. Missing
records are unknown and records older than the health window are stale. Model
identity remains unknown unless the runtime reports it.

Quota observations retain their source, confidence, observation time and optional
reset time. Scheduling ignores estimates and future observations. A measured
low quota continues to block ordinary scheduling until replaced or its reset
time arrives. Unknown quota is never converted to a percentage. A reset time
is reported only when provided by the observation.

The routing view lists role-qualified candidates. Current benchmark evidence,
general capabilities and quota eligibility are required. For a failed cloud
assignment with one explicit role tag, propose a bounded successor with
`py scripts/swarm.py failover TASK_ID`. The proposal remains awaiting owner
approval. It does not call a provider or replay the failed task. The chain is
limited to three distinct attempts and excludes recently degraded routes.

Inspect the exact proposed assignment before approving it through the existing
interactive workflow. Recovery summaries report completed and outstanding
actions from recorded results. Inspect partial effects before submitting any
replacement assignment. Recovery never automatically replays actions.

The local tests use synthetic observations and assignments. Live provider
availability, actual model identity and current quota require separate authorized
evidence. Remote approvals and running-process interruption remain blocked
pending independent review.
