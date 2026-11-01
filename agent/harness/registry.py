"""Explicit product descriptors. Bootstrap and CLI contain no vendor branches."""

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Callable

from .runtime import HarnessRuntime
from ..exec.environment import EnvironmentPolicy


@dataclass(frozen=True)
class HarnessOption:
    name: str
    description: str
    kind: str = "json"
    nullable: bool = False
    choices: tuple[object, ...] = ()

    def validate(self, value: object) -> None:
        if value is None and self.nullable:
            return
        valid = {
            "json": True,
            "string": isinstance(value, str),
            "path": isinstance(value, (str, Path)),
            "number": isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value),
            "boolean": isinstance(value, bool),
        }
        if self.kind not in valid or not valid[self.kind]:
            raise ValueError(f"{self.name} must be {self.kind}")
        if self.choices and value not in self.choices:
            raise ValueError(f"{self.name} must be one of {self.choices}")


@dataclass(frozen=True)
class HarnessDescriptor:
    name: str
    build: Callable[[dict, Path | None, dict, EnvironmentPolicy | None], HarnessRuntime]
    options: tuple[HarnessOption, ...] = ()
    description: str = ""

    def __post_init__(self):
        if not self.name or not callable(self.build):
            raise ValueError("Descriptor requires a name and runtime constructor")
        names = [option.name for option in self.options]
        if len(names) != len(set(names)):
            raise ValueError("Descriptor option names must be unique")

    def validateOptions(self, overrides: dict) -> None:
        schema = {option.name: option for option in self.options}
        for name, value in overrides.items():
            if name not in schema:
                raise ValueError(f"Unknown {self.name} option: {name}")
            schema[name].validate(value)


class HarnessRegistry:
    def __init__(self):
        self._descriptors: dict[str, HarnessDescriptor] = {}

    def register(self, descriptor: HarnessDescriptor) -> None:
        if descriptor.name in self._descriptors:
            raise ValueError(f"Harness already registered: {descriptor.name}")
        self._descriptors[descriptor.name] = descriptor

    def get(self, name: str) -> HarnessDescriptor:
        if name not in self._descriptors:
            raise KeyError(f"Harness is not registered: {name}")
        return self._descriptors[name]

    def descriptors(self) -> tuple[HarnessDescriptor, ...]:
        return tuple(self._descriptors.values())
