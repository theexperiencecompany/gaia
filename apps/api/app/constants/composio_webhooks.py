"""The queue a Composio webhook delivery's work takes, and the keys that make each delivery count once."""

from typing import Final

#: Its own queue: one mailbox's burst (3,000 events in minutes) never holds up any other job.
COMPOSIO_WEBHOOK_QUEUE: Final[str] = "arq:queue:composio-webhooks"
#: Below the database pool (POSTGRES_POOL_SIZE), so a burst leaves connections for requests.
COMPOSIO_WEBHOOK_QUEUE_MAX_JOBS: Final[int] = 5

#: The Standard Webhooks header that names a delivery.
WEBHOOK_ID_HEADER: Final[str] = "webhook-id"

DISPATCH_TRIGGER_EVENT_TASK: Final[str] = "dispatch_trigger_event"
EXPIRE_CONNECTION_TASK: Final[str] = "expire_composio_connection"

#: ARQ holds one job per id, so two copies of a delivery arriving together queue one.
DELIVERY_JOB_ID: Final[str] = "composio:{webhook_id}"
#: Set once a delivery's work is queued; a copy Composio sends later is ignored.
DELIVERY_ACCEPTED_KEY: Final[str] = "webhook:composio:{webhook_id}"
#: Outlives the five minutes either side of now a signed copy is admitted for, so no replay outlasts it.
DELIVERY_ACCEPTED_TTL: Final[int] = 3600
