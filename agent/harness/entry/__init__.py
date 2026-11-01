"""Native entry registration; each ordinary builder returns one new runtime."""

from ..registry import HarnessRegistry
from ..native import nativeDescriptor
from .opencode import openCodeDescriptor

registry = HarnessRegistry()
registry.register(openCodeDescriptor())
registry.register(nativeDescriptor())
