# Draft design increment: remote execution attempt fencing

This is a non-normative implementation increment for a future RemoteExecutor, not a replacement for the ratified Scheduler, WorkerExecutor, TaskRequest, WorkerMessage or CAS contracts. No network listener, remote service, remote task execution or new task state is introduced.

## Implemented

RemoteAttemptFence is a controller-owned, single-owner C++20 helper for one live attempt per executor. Identity includes controller epoch, task ID, worker ID and monotonically increasing generation. Time is exclusively the controller's steady clock. An authenticated heartbeat for the current attempt may extend a positive TTL (max 1 hour); deadline equality is expired. Cancellation/transport loss revokes the exact attempt. An expired or revoked attempt cannot renew or complete, and completion admission is one-use. No clock synchronization required. The future host must generate a fresh unique epoch per controller lifetime, never reuse the identity namespace across concurrent executors, and authenticate all messages independently. This helper alone does not provide authentication, durable execution or exactly-once computation.

## Integration gates

1. Preserve Scheduler as sole allocator and retry/cancellation authority (scheduler-design.md). No independent distributed queue. A future executor must allocate attempts only for Scheduler requests and surface transport loss as the established recoverable WorkerEvent failure.
2. Versioned authenticated transport: mutual TLS or equivalent enrolled peer identity, bounded message sizes, task-scoped permissions, allowlisted adapters (no arbitrary command execution). Keep framed local protobuf worker IPC unchanged behind the agent. Controller-generated attempt identity must accompany all remote envelopes. Never use a worker clock for admission.
3. Materialize input artifacts by digest into attempt-specific staging; verify bytes and manifest. Workers cannot access controller project.db or CAS directly. Stage outputs and validate before admission. Serialize fence Complete, CAS publication and terminal event under controller ownership; define transaction/recovery semantics before claiming exactly-once publication. Do not treat a heartbeat as proof of completed work.
4. Scheduler persists its existing task/run records; interrupted runs reconcile through existing resume/retry rules. New epoch on restart fences old attempts. Artifact ingestion and recovery must be exercised against crash boundaries, not only memory tests.
5. Test first with two local mock agents, then two Windows hosts over LAN, including link loss, delayed results, replay, cancellation, corrupted bytes and resource constraints. Only independent DAG tasks may be dispatched concurrently; no claim of pooled GPU memory or arbitrary distributed COLMAP.

## Evidence

Local Linux: compiled the exact header with g++ C++20 and -Wall -Wextra -Wpedantic -Wconversion -Werror. A standalone assertion harness passed six scenario groups covering expiry, replacement, stale completion, renewal, restart, cancellation, wrong IDs, bad TTL, clock regression and deadline overflow. Six corresponding GTest cases are registered in the existing unit target; full core CI and Windows compilation are pending. No new dependencies. ProcessExecutor and scheduler behavior are unchanged.
