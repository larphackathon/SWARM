# Qwen Connecting Agent

Qwen3.5-9B runs at `http://127.0.0.1:8081`. The bridge summarizes task context
without granting permissions. `connect` displays the original request and
summary before the user sends them to the Cloud Lead. `brief` returns a local
summary without contacting a cloud provider. Task submission, status and
results use the validated SWARM interface. Failures and timeouts are reported
to the caller. The Cloud Lead owns decisions and review.
