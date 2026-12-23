"""What an app learner's run is told about accounts it could not finish."""

from app.agents.prompts.app_learner_prompts import APP_LEARNER_RUN_GUIDANCE
from app.constants.task_work import (
    APP_LEARNER_REF_ID,
    APP_LEARNER_RETRY_MARKER,
    MAX_NEXT_CHECK_AHEAD,
)
from app.models.external_ref_models import ExternalRefSource


class TestAnAccountThatCouldNotBeSavedIsReadAgain:
    """A learned-through line only says how far a pass got, so a failed save must say so on the line.

    A stale date alone would wait for a reconnect that may never come, and the periodic
    check would find nothing to do once every account had a line.
    """

    @staticmethod
    def _steps() -> tuple[str, str]:
        guidance = APP_LEARNER_RUN_GUIDANCE.format(ref_id=APP_LEARNER_REF_ID)
        learn = guidance.split("2. An account", 1)[0]
        checkpoint = guidance.split("4. Build your record", 1)[1].split("5. Of all", 1)[0]
        return learn, checkpoint

    def test_the_run_selects_an_account_marked_for_retry(self) -> None:
        learn, _ = self._steps()

        assert f'ends "{APP_LEARNER_RETRY_MARKER}"' in learn

    def test_the_run_marks_the_line_when_a_fact_could_not_be_saved(self) -> None:
        _, checkpoint = self._steps()

        assert f'end the line "{APP_LEARNER_RETRY_MARKER}"' in checkpoint
        # And clears it once everything saved, so a good run stops being retried.
        assert f'drop any "{APP_LEARNER_RETRY_MARKER}"' in checkpoint

    def test_the_periodic_check_re_reads_an_account_whose_line_went_stale(self) -> None:
        learn, _ = self._steps()

        # Without this the 14-day check is a no-op: every account would already have a line.
        assert f"older than {MAX_NEXT_CHECK_AHEAD.days} days" in learn


def test_the_learner_is_never_listed_as_work() -> None:
    assert ExternalRefSource.APP_LEARNER.stands_open
