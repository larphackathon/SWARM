# Local Terminal Agent

The execution interface is `py scripts/swarm.py execute ID`. It receives
validated assignments from the Cloud Lead, requires an exact human approval,
and runs bounded list, read, write and validation actions in the canonical workspace.
Results and file hashes are recorded under `.agent-runtime/swarm-v3/tasks/`.

Writes require an expected previous SHA-256 or null for a new file. Commands
are argument arrays for supported tests or read-only Git checks. The interface
cannot approve tasks, change its policy or run arbitrary shell commands.
The Cloud Lead reviews the evidence and creates any correction assignment.
