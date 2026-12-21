# Unit Tests — Workers

Tests for the ARQ background task functions (`app/workers/tasks/`). These workers run outside the HTTP request cycle on a separate Redis-backed queue.

The focus is on the task's decision logic: which users or records are selected for processing, what jobs are enqueued, how partial failures are handled, and what the summary string returned to the job scheduler looks like. Database repositories and the Redis pool are mocked so tests run without any infrastructure.

Where tests inspect the arguments passed to a repository method, they verify the actual arguments — not just that the method was called.
