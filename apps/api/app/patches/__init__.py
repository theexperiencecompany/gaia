"""Apply patches to third-party components lazily when each upstream library is imported."""

from .loader import install

install()
