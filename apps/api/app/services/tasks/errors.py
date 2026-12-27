"""The ways a request about a task is refused."""

from app.constants.error_codes import (
    ASK_LINK_OVER,
    REMINDER_NOT_FIRED,
    TASK_NOT_FOUND,
    TASK_RULE_BROKEN,
)
from app.utils.errors import AppError, create_error


class BrokeOffError(Exception):
    """What stopped a run's work, with why in words its user reads when somebody knows them."""

    def __init__(self, message: str, why: str | None = None) -> None:
        super().__init__(message)
        self.why = why


def task_not_found(task_id: str) -> AppError:
    """Say the task is not one of the user's, whether or not it is someone else's."""
    return create_error(
        "That task doesn't exist", status_code=404, code=TASK_NOT_FOUND, task_id=task_id
    )


def reminder_not_rung(task_id: str) -> AppError:
    """Say there is no ring of the reminder left to put off."""
    return create_error(
        "That reminder can't be snoozed any more.",
        status_code=404,
        code=REMINDER_NOT_FIRED,
        task_id=task_id,
    )


def template_not_found(reference: str) -> AppError:
    """Say nothing is published under a reference."""
    return create_error(
        "That template doesn't exist", status_code=404, code=TASK_NOT_FOUND, reference=reference
    )


def rule_broken(message: str) -> AppError:
    """Say which rule of a task the request breaks, in words the page can show."""
    return create_error(message, status_code=422, code=TASK_RULE_BROKEN)


def nothing_asked() -> AppError:
    """Say the question was answered already, or its time ran out."""
    return create_error(
        "GAIA isn't waiting for an answer any more", status_code=409, code=TASK_RULE_BROKEN
    )


def still_replying() -> AppError:
    """Say GAIA is still looking into what the user asked back."""
    return create_error(
        "GAIA is still looking into what you asked", status_code=409, code=TASK_RULE_BROKEN
    )


def not_changed() -> AppError:
    """Say the change did not come out right, so the text the user reads is still the old one."""
    return create_error(
        "GAIA couldn't make that change. Say it another way, or change the text yourself.",
        status_code=422,
        code=TASK_RULE_BROKEN,
    )


def changed_in_gmail() -> AppError:
    """Say the mail the user read here is no longer the draft Gmail has."""
    return create_error(
        "This mail was changed or sent in Gmail. Open it there.",
        status_code=409,
        code=TASK_RULE_BROKEN,
    )


def file_not_there() -> AppError:
    """Say an ask has no such file, or no longer waits; the same for a file of somebody else's."""
    return create_error("That file isn't here any more", status_code=404, code=TASK_NOT_FOUND)


def link_not_found() -> AppError:
    """Say nothing listens on a link, whether it never did or its task is gone."""
    return create_error("Nothing listens here", status_code=404, code=TASK_NOT_FOUND)


def ask_link_over() -> AppError:
    """Say a link to what waits for the user no longer opens it."""
    return create_error(
        "This link is over. Open GAIA to see what needs you.",
        status_code=401,
        code=ASK_LINK_OVER,
    )


def request_refused() -> AppError:
    """Say a request to a link is not signed the way it asks for, and nothing more."""
    return create_error(
        "This request isn't signed correctly", status_code=401, code=TASK_RULE_BROKEN
    )
