"""Import the concrete harnesses so their names register with the base."""

from .opencode import OpenCodeHarness
from ..native import NativeHarness

__all__ = ["NativeHarness", "OpenCodeHarness"]
