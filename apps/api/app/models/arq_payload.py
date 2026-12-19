"""Base for models ARQ pickles into a job's arguments."""

from collections.abc import Mapping

from pydantic import BaseModel


class ArqPayload(BaseModel):
    """A model that outlives a deploy in the queue: unpickling fills the fields added since."""

    def __setstate__(self, state: Mapping[str, object]) -> None:
        """Unpickle with defaults for fields added since: pydantic skips them when restoring state."""
        super().__setstate__(dict(state))
        for name, info in type(self).model_fields.items():
            self.__dict__.setdefault(name, info.get_default(call_default_factory=True))
