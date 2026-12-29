# Supervised command line workflow

This is SWARM's older, separate workflow. A Cloud Lead proposes an exact
assignment, you approve it in your own terminal, and a local Terminal Agent
carries it out. The browser app does not need any of it. For the app, start with
the [README](../README.md).

## Start the supervised workflow

From PowerShell in the project directory run

```powershell
py scripts\swarm.py doctor
py scripts\swarm.py plan
```

The structured bridge selects an enabled, verified Cloud Lead. A fresh clone
starts with all providers disabled. Configure and qualify your own route first.
Enter a task and
review the outbound prompt before typing `SEND`. The lead returns a validated
assignment and task ID without executing it. Approve and execute that ID, then
run `py scripts\swarm.py assess TASK_ID` to request a Cloud Lead review.
Use `--context-file relative/path` to include a file or `--qwen` for a local
Qwen summary. The outbound prompt is shown before sending.

For an interactive Claude Code session, run
`py scripts\swarm.py start --capability coding`. Native permission prompts
and existing hooks remain active. OpenCode profiles and an adapter support
verified OpenCode routes.

For an optional Qwen brief, start the existing loopback server in another
window with `.\scripts\Start-Qwen.ps1`, then run
`py scripts\swarm.py connect --capability coding`. Review the brief and type
`SEND` to share it with the selected lead.

## Approve a task

The lead submits an assignment and returns its ID. In your own terminal run

```powershell
py scripts\swarm.py approve TASK_ID
```

Review the full assignment before typing the displayed approval phrase. The
lead can then request execution and inspect results. You can also run

```powershell
py scripts\swarm.py execute TASK_ID
py scripts\swarm.py status TASK_ID
```

Approval covers one exact assignment for 15 minutes and is consumed on
execution. Changes and cloud consultations both require approval. An assignment
cannot grant itself approval.

## Components

- `scripts/swarm.py` and `scripts/swarm_core/` implement the communication,
  terminal, approval, provider and task-state interfaces.
- `.agent-inbox/` holds Cloud Lead assignment proposals before submission.
- Copy `config/swarm-providers.example.json` to the ignored local
  `config/swarm-providers.json` for route configuration.
- `.claude/agents/swarm-cloud-lead.md` and `.opencode/agents/` contain runtime
  profiles. `profiles/` describes the local roles.
- `.agent-runtime/swarm-v3/` holds task records, probes and demonstration evidence.
- Local archives preserve the previous system.

## Continuity and dashboard

Run `py scripts/swarm.py dashboard` for the loopback read-only console.
Task saves checkpoint locally. Use `py scripts/swarm.py continuity resume TASK_ID`
to verify recorded file hashes before resuming. See [continuity](CONTINUITY.md)
and [remote setup](REMOTE.md) for operational details and limitations.

See [the runbook](RUNBOOK.md) and [architecture](ARCHITECTURE.md).
See [security](../SECURITY.md) and [contributing](../CONTRIBUTING.md).
See [testing](TESTING.md) for verification instructions and limitations.
In a copy of the repository, run `py -m unittest discover -s tests -v` for local tests.
The ZIP has no tests.

## SWARM practical prototype

From PowerShell, set `$py = Join-Path $env:LOCALAPPDATA 'Python\bin\python.exe'`.
Run `& $py scripts\swarm.py prototype prepare`. It asks for a short task
description, then submits a fixed read-only assignment that inspects the Muse
integration report and runs the offline Muse and local-completion tests. It
does not call a model. Review the exact assignment and hash with
`& $py scripts\swarm.py approve TASK_ID`, execute with
`& $py scripts\swarm.py execute TASK_ID`, and inspect with
`& $py scripts\swarm.py prototype report TASK_ID`. An accepted terminal review
is recorded with
`& $py scripts\swarm.py review TASK_ID accept "Reviewed test evidence"`.
The dashboard shows the task record after its next refresh, but remains
read-only. This safe demo does not claim an AI provider was selected; current
provider eligibility and Muse availability are reported separately.
