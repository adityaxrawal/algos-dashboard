"""Registers the reference plugin (discovered on app start)."""

from ..registry import register
from .strategy import ReferenceSma

register("reference-sma", ReferenceSma)

__all__ = ["ReferenceSma"]
