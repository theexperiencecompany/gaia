"""Following a mail thread, as a fixed job."""

from app.constants.mail_threads import (
    GMAIL_CREATE_DRAFT_TOOL,
    GMAIL_DELETE_DRAFT_TOOL,
    GMAIL_UPDATE_DRAFT_TOOL,
)
from app.models.mail_thread_models import MailDecision
from app.services.tasks.jobs.mail_thread.acting import act
from app.services.tasks.jobs.mail_thread.deciding import question
from app.services.tasks.jobs.mail_thread.facts import MailFacts, gather
from app.services.tasks.jobs.names import JobName
from app.services.tasks.jobs.shape import Job

MAIL_THREAD_JOB: Job[MailFacts, MailDecision] = Job(
    name=JobName.MAIL_THREAD,
    gather=gather,
    ask=question,
    act=act,
    writes=frozenset({GMAIL_CREATE_DRAFT_TOOL, GMAIL_UPDATE_DRAFT_TOOL, GMAIL_DELETE_DRAFT_TOOL}),
)
