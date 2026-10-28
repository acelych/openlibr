"""Native entry registration; each ordinary builder returns one new runtime."""

from ..registry import HarnessRegistry
from .opencode import openCodeDescriptor

registry = HarnessRegistry()
registry.register(openCodeDescriptor())
