"""The Inbox desk's morning, as a fixed job."""

from app.services.tasks.jobs.inbox_desk.acting import act
from app.services.tasks.jobs.inbox_desk.deciding import DeskDecision, decide
from app.services.tasks.jobs.inbox_desk.reading import DeskFacts, gather
from app.services.tasks.jobs.names import JobName
from app.services.tasks.jobs.shape import Job

INBOX_DESK_JOB: Job[DeskFacts, DeskDecision] = Job(
    name=JobName.INBOX_DESK, gather=gather, decide=decide, act=act
)
