# SWARM runbook

## Daily operation

Run `py scripts\swarm.py start --capability coding` in the canonical workspace.
The native Claude session uses manual permissions and retains existing hooks.
For a structured session, run `py scripts\swarm.py plan`. Enter the task,
review the displayed outbound prompt and type `SEND`. The Cloud Lead returns
a proposal, which is validated and saved without execution. Optional
`--context-file relative/path` includes a workspace file and `--qwen` adds
a local Qwen summary. Review all outbound content before sending.
For a correction, integration step or independent check, use
`plan --after TASK_ID` to relay the previous evidence and link the follow-up.

After approval and execution, run `py scripts\swarm.py assess ID`. Review
the evidence to be sent and type `SEND` to request a Cloud Lead review.
The result is recorded as an advisory review. The structured path needs no
native agent write or shell permission.
Use `py scripts\swarm.py providers` to inspect the registry and
`py scripts\swarm.py route lead coding` or
`py scripts\swarm.py route specialist read-tool` to inspect selection.
Specify a verified route with `--lead ID` when it matches the requested capability.
For example, use `start --capability coding --prefer reliability`. Repeat
`--capability` or `--prefer` for multiple requirements or priorities.
Use `--min-privacy 3` to reject routes below that operator rating.

The lead submits work using `submit FILE` or `submit -` for JSON on stdin.
The launcher provides a project-local `.agent-inbox/` for assignment files.
The owner runs `approve ID` in an interactive terminal, reviews the full
assignment and types the displayed phrase. The lead can then call `execute ID`
and `status ID`. The lead records its review with
`review ID accept "evidence and reasoning"` or `review ID correct "reason"`.
Review records are advisory and do not prove independent verification.
Use `cancel ID` to cancel an unexecuted assignment without deleting its record.

## Assignment formats

Terminal assignments use this shape

```json
{
  "version": 1,
  "kind": "terminal",
  "goal": "Create a sandbox note",
  "actions": [
    {"type": "write", "path": ".agent-test-sandbox/example-note.txt",
     "content": "Hello", "expected_sha256": null}
  ]
}
```

Use a new path for each new file. List a directory with
`{"type":"list","path":"."}` or a relative directory path. For an existing file, submit a read action
first and use its returned SHA-256 as `expected_sha256`. Read actions use
`{"type":"read","path":"relative/file"}`. Run actions use argument arrays,
for example `{"type":"run","argv":["python","-m","unittest","discover","-s","tests"],"timeout":120}`.
Supported commands are Python unittest/pytest validation and
`git status --short` or `git diff --stat`. Shell commands, installs, destructive
Git operations and network commands are outside this interface.

Cloud assignments use version 1, kind `cloud`, goal, provider, capabilities
and prompt. Set provider to `auto` to select a matching verified specialist.
Only the approved prompt is sent by the specialist adapter. A response is
untrusted advice and cannot execute actions.

## Qwen bridge

Start `.\scripts\Start-Qwen.ps1` in a separate PowerShell window if needed.
It binds to `127.0.0.1:8081` with one slot. The model can require substantial RAM.
Run `py scripts\swarm.py connect --capability coding` and review the brief
before sending it. `brief FILE` produces a local-only summary.
Cloud-only `start` does not require Qwen.

## Provider qualification

`py scripts\swarm.py probe ID` requests interactive permission before sending
a synthetic read-tool test to that provider. Add `--capability coding` or
another supported capability to run a small task-specific qualification.
It records evidence under
`.agent-runtime/swarm-v3/probes/` and never enables the route automatically.
The current registry records the verified read-tool probes. A read probe
establishes tool execution for that route and time, not domain expertise.
Other capabilities remain candidates until independently qualified. An owner
can run `py scripts\swarm.py activate ID EVIDENCE_PATH` after reviewing a
successful task-specific probe. This promotes only that specialist capability
and requires interactive approval. A lead role also requires separate verification
of planning and the SWARM interface before an owner updates the registry.
Do not enable a lead role without verifying planning and the SWARM interface.

## Recovery

Inspect `status ID` and the recorded hashes and command output. If a process
stopped while running, use `recover ID` after confirming no execution remains
active. This marks the task interrupted and does not retry it. Inspect any
partial changes and submit a new assignment if needed. Preserve runtime history.

## Live demonstration

Use a harmless sandbox assignment and review its exact hash in an interactive terminal. Keep task records and provider probe evidence local under .agent-runtime/.

## Limits

The gate is a same-user supervisory mechanism. It cannot protect against a
malicious process running as the owner. Native CLI permissions and operating
system isolation remain important. Review all test code and command output
before sharing it with a cloud provider. No service should bind beyond loopback.
