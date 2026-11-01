"""Ordinary runtime binding for the upstream Agent entry; no product imports."""

from collections.abc import Callable, Mapping
from copy import deepcopy
from pathlib import Path

from .exec.environment import EnvironmentPolicy
from .harness.registry import HarnessRegistry
from .harness.runtime import HarnessRuntime


def _defaultRegistry() -> HarnessRegistry:
    from .harness.entry import registry

    return registry


def _workspace(value: object) -> Path:
    if not isinstance(value, (str, Path)) or not str(value):
        raise ValueError("workspace must be a nonempty path string or Path")
    return Path(value).expanduser().resolve()


def bindRuntime(
    *,
    harness: str,
    workspace: str | Path | None = None,
    model: str | None = None,
    harnessOptions: Mapping | None = None,
    environmentPolicy: EnvironmentPolicy | None = None,
    registry: HarnessRegistry | None = None,
) -> Callable[[], HarnessRuntime]:
    """Freeze explicit product settings and return a fresh-runtime callable.

    The selected descriptor validates product options before any runtime
    resource can be opened. Shortcut values are part of the same frozen
    settings snapshot; conflicting product options are rejected rather than
    silently resolved.
    """
    if not isinstance(harness, str) or not harness:
        raise ValueError("harness must be a nonempty product name")
    if harnessOptions is None:
        options = {}
    elif isinstance(harnessOptions, Mapping):
        options = deepcopy(dict(harnessOptions))
    else:
        raise TypeError("harnessOptions must be a mapping or None")
    if environmentPolicy is not None and not isinstance(environmentPolicy, EnvironmentPolicy):
        raise TypeError("environmentPolicy must be an EnvironmentPolicy or None")
    selected = registry if registry is not None else _defaultRegistry()
    if not isinstance(selected, HarnessRegistry):
        raise TypeError("registry must be a HarnessRegistry or None")
    descriptor = selected.get(harness)
    frozenPolicy = (
        deepcopy(environmentPolicy)
        if environmentPolicy is not None else EnvironmentPolicy()
    )

    configuredWork = options.get("workDirectory")
    if configuredWork is not None:
        options["workDirectory"] = _workspace(configuredWork)
    if workspace is not None:
        projectDirectory = _workspace(workspace)
        if configuredWork is not None and options["workDirectory"] != projectDirectory:
            raise ValueError("workspace conflicts with harnessOptions.workDirectory")
    elif configuredWork is not None:
        projectDirectory = options["workDirectory"]
    else:
        projectDirectory = Path.cwd().resolve()
    if model is not None:
        if not isinstance(model, str) or not model:
            raise ValueError("model must be a nonempty string or None")
        configured = options.get("model")
        if configured is not None and configured != model:
            raise ValueError("model conflicts with harnessOptions.model")
        options["model"] = model

    descriptor.validateOptions(options)
    frozenOptions = deepcopy(options)

    def build() -> HarnessRuntime:
        return descriptor.build({}, projectDirectory, deepcopy(frozenOptions), frozenPolicy)

    return build
