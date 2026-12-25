"""What an effect raises when running it again would not help."""


class EffectGivenUpError(Exception):
    """Do not run this effect again: it can never succeed, or it may already have acted."""
