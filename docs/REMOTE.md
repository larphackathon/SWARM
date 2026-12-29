# Remote control and threat model

Remote control is disabled by default. The relay and outbound agent are optional. No service is started by the dashboard. The relay binds to loopback with TLS and requires a certificate and private key supplied by the owner. Hosting it or exposing it through a proxy requires explicit authorization and a separate security review. Never expose the Qwen endpoint or local execution API.

The relay stores hashes of high-entropy agent and device tokens. Pair codes are single-use and expire after five minutes. Device sessions expire after eight hours. Device scopes control viewing, requesting execution or cancellation, requesting owner approval, stopping remote work and managing paired devices. A managing device cannot grant scopes it does not hold. Revocation and stop are checked again before a queued action is dispatched. Requests are bound to task IDs and assignment hashes. The existing local approval gate remains authoritative.

The relay is trusted for device authentication and request integrity. A compromised relay can forge requests within the local agent's supported actions. It cannot approve an assignment or bypass the existing approval digest and expiry checks. Use a dedicated host, restricted access, encrypted storage and backups. The agent publishes task IDs, statuses, hashes, provider identities and cached resource readings. It does not publish prompts or file contents. Treat even this metadata as private.

Relay audit entries form a hash chain. Run `py scripts/swarm_remote.py audit-verify RELAY_DATABASE` to check it. Store the reported head separately to detect truncation or wholesale rewriting.

The remote stop blocks new remote dispatch. It does not terminate an already running local process. Claimed jobs are never automatically replayed after a crash. Inspect local task records and relay audit records before recovery. Remote approval requests enter the local inbox and require the owner to approve in an interactive terminal. Remote approval of exact assignments and an interrupting emergency stop remain unimplemented.

## Setup after authorization

On the relay host, run `py scripts/swarm_remote.py relay-init RELAY_DATABASE` interactively and store the one-time token in a secure local environment as `SWARM_RELAY_AGENT_TOKEN`. Start the loopback TLS service with `py scripts/swarm_remote.py relay-serve RELAY_DATABASE --cert CERT_PATH --key KEY_PATH`. The certificate must be trusted by the connecting client. Keep the database and key outside the repository.

On the SWARM machine, set the same token through your secure environment and run `py scripts/swarm_remote.py pair --url https://RELAY_ORIGIN --scopes view` to issue a code. Open the relay HTTPS origin on the device and enter the code. Add scopes only when needed. Run `py scripts/swarm_remote.py agent --url https://RELAY_ORIGIN` to publish status and poll for requests. The command requires explicit confirmation before sending data. Use `py scripts/swarm_remote.py inbox` to inspect local approval requests. Use `reset-stop` on the local agent to resume remote dispatch after investigating a stop.
