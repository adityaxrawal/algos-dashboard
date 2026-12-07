"""Registers the equity-sleeve plugin (prereg docs/research/prereg/eq-sleeve.md)."""

from ..registry import register
from .strategy import EquitySleeve

register("equity-sleeve", EquitySleeve)

__all__ = ["EquitySleeve"]
