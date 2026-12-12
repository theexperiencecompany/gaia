"""Base of the models whose shape another system or a model owns."""

from pydantic import BaseModel


class WireModel(BaseModel):
    """A shape that crosses the process whole: sent to or parsed from a third party or an LLM, so no code reads each field."""
