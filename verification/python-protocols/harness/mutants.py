"""A small change to a model that breaks its rule: proof the check can fail."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Mutant:
    """Replace one exact snippet of model.py; TLC must then report the named invariant broken."""

    change: str
    text: str
    becomes: str
    breaks: str

    def apply(self, model_source: str) -> str:
        """Return the mutated model; the snippet must appear exactly once."""
        count = model_source.count(self.text)
        if count != 1:
            raise ValueError(
                f"mutant {self.change!r}: its snippet appears {count} times in model.py, not once"
            )
        return model_source.replace(self.text, self.becomes)
