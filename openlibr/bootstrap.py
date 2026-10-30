"""Ordinary construction, not a factory hierarchy or a running service."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Iterable

from .agent.context import ContextAssembler
from .agent.executor import AgentExecutor
from .config import Config
from .harness.registry import HarnessRegistry
from .harness.exec.environment import EnvironmentPolicy


def createExecutor(
    config: Config, name: str | None = None, *, projectDirectory: Path | None = None,
    overrides: dict | None = None, registry: HarnessRegistry | None = None,
    assembler: ContextAssembler | None = None, environmentPolicy: EnvironmentPolicy | None = None,
) -> AgentExecutor:
    if registry is None:
        from .harness.entry import registry
    settings = Config(config.configFile, config.toDict())
    descriptor = registry.get(name if name is not None else settings.defaultHarness)
    options = deepcopy(overrides or {})
    descriptor.validateOptions(options)

    def buildRuntime():
        return descriptor.build(settings, projectDirectory, deepcopy(options), environmentPolicy)

    return AgentExecutor(assembler if assembler is not None else ContextAssembler(), buildRuntime)


def validateWorkflowResources(
    config: Config,
    materialDirectories: Iterable[Path] = (),
    protectedRoot: Path | None = None,
) -> None:
    libraryRoot = _protectedRoot(config, protectedRoot)
    materials = _resolveMaterials(materialDirectories)
    _assertWorkflowIsolation(
        config, libraryRoot, _workflowPolicy(config, libraryRoot, materials), materials,
    )


def createWorkflowExecutor(
    config: Config,
    workDirectory: Path,
    materialDirectories: Iterable[Path] = (),
    taskDirectory: Path | None = None,
    protectedRoot: Path | None = None,
) -> AgentExecutor:
    libraryRoot = _protectedRoot(config, protectedRoot)
    materials = _resolveMaterials(materialDirectories)
    policy = _workflowPolicy(config, libraryRoot, materials, taskDirectory)
    _assertWorkflowIsolation(
        config, libraryRoot, policy, materials,
        work=workDirectory, taskDirectory=taskDirectory,
    )
    return createExecutor(
        config, projectDirectory=workDirectory, environmentPolicy=policy,
    )


def _workflowPolicy(
    config: Config, libraryRoot: Path, materials: tuple[Path, ...],
    taskDirectory: Path | None = None,
) -> EnvironmentPolicy:
    policy = EnvironmentPolicy.fromConfig(config)
    writablePaths = policy.writablePaths
    if taskDirectory is not None:
        writablePaths = (*writablePaths, taskDirectory)
    return replace(
        policy,
        protectedRoots=_protectedResources(config, libraryRoot),
        workspaceAccess="read-only",
        readOnlyPaths=(*policy.readOnlyPaths, *materials, Path(__file__).resolve().parent),
        writablePaths=writablePaths,
    )


def _protectedResources(config: Config, libraryRoot: Path) -> tuple[Path, ...]:
    """Host resources a workflow Agent must never see through a mount."""
    roots = [libraryRoot, config.configFile]
    for name in ("state", "logs", "opencodeDatabase", "opencodeConfig"):
        path = config.getPath(name)
        if path is not None:
            roots.append(path)
    unique = []
    for root in roots:
        resolved = Path(root).expanduser().resolve()
        if resolved not in unique:
            unique.append(resolved)
    return tuple(unique)


def _resolveMaterials(materialDirectories: Iterable[Path]) -> tuple[Path, ...]:
    return tuple(Path(path).expanduser().resolve() for path in materialDirectories)


def _protectedRoot(config: Config, protectedRoot: Path | None) -> Path:
    value = protectedRoot if protectedRoot is not None else config.getPath("library")
    if value is None:
        raise ValueError("Workflow execution requires a configured knowledge library")
    return Path(value).expanduser().resolve()


def _assertWorkflowIsolation(
    config: Config, libraryRoot: Path, policy: EnvironmentPolicy,
    materials: tuple[Path, ...], *, work: Path | None = None,
    taskDirectory: Path | None = None,
) -> None:
    if policy.mode != "sandbox":
        raise ValueError(
            "Workflow execution requires sandbox mode; host mode cannot isolate the knowledge library"
        )
    roots = policy.protectedRoots or (libraryRoot,)
    for name, value in config.toDict()["paths"].items():
        if name == "library" or value is None:
            continue
        _assertOutside("paths." + name, config.resolvePath(value), libraryRoot)
    for path in policy.readOnlyPaths:
        _assertOutsideRoots("readOnlyPaths entry", path, roots, libraryRoot)
    for path in policy.writablePaths:
        _assertOutsideRoots("writablePaths entry", path, roots, libraryRoot)
    for path in policy.runtimePaths:
        _assertOutsideRoots("runtimePaths entry", path, roots, libraryRoot)
    _assertOutsideRoots("Temporary directory", policy.tempRoot, roots, libraryRoot)
    for binding in policy.bindings:
        _assertOutsideRoots("binding source", binding.source, roots, libraryRoot)
        target = _bindingTarget(binding.target, work, policy.tempRoot)
        if target is not None:
            _assertOutsideRoots("binding target", target, roots, libraryRoot)
    for material in materials:
        _assertOutsideRoots("Material directory", material, roots, libraryRoot)
        _assertNotWithin("Temporary directory", policy.tempRoot, material)
        for path in policy.writablePaths:
            _assertDisjoint("Writable path", path, material)
        for binding in policy.bindings:
            if not binding.writable:
                continue
            _assertDisjoint("Writable binding source", binding.source, material)
            target = _bindingTarget(binding.target, work, policy.tempRoot)
            if target is not None:
                _assertDisjoint("Writable binding target", target, material)
        if work is not None:
            _assertDisjoint("Workspace", work, material)
        if taskDirectory is not None:
            _assertDisjoint("Task metadata directory", taskDirectory, material)
    if work is not None:
        _assertOutsideRoots("Workspace", work, roots, libraryRoot)
    if taskDirectory is not None:
        _assertOutsideRoots("Task metadata directory", taskDirectory, roots, libraryRoot)


def _bindingTarget(
    target: str | None, work: Path | None, tempRoot: Path,
) -> Path | None:
    if target is None:
        return None
    value = str(target)
    value = value.replace("${WORKSPACE}", str(work if work is not None else tempRoot))
    value = value.replace("${RUN}", str(tempRoot)).replace("${HOME}", str(tempRoot))
    if "${" in value:
        raise ValueError(f"Unsupported binding target placeholder: {target}")
    path = Path(value).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(
            "Binding target must be absolute or use HOME/WORKSPACE/RUN placeholders"
        )
    return path


def _assertOutside(label: str, path: Path, libraryRoot: Path) -> None:
    _assertOutsideRoots(label, path, (libraryRoot,), libraryRoot)


def _assertOutsideRoots(
    label: str, path: Path, roots: tuple[Path, ...], libraryRoot: Path,
) -> None:
    resolved = _resolved(path)
    for root in roots:
        if not _overlaps(resolved, _resolved(root)):
            continue
        if _resolved(root) == _resolved(libraryRoot):
            raise ValueError(
                f"{label} must not overlap the knowledge library: {resolved}"
            )
        raise ValueError(
            f"{label} must not overlap protected resource {root}: {resolved}"
        )


def _assertDisjoint(label: str, path: Path, material: Path) -> None:
    resolved = _resolved(path)
    if _overlaps(resolved, material):
        raise ValueError(
            f"{label} must not overlap material directory: {resolved}"
        )


def _assertNotWithin(label: str, path: Path, material: Path) -> None:
    resolved = _resolved(path)
    root = _resolved(material)
    if resolved == root or resolved.is_relative_to(root):
        raise ValueError(
            f"{label} must not be inside material directory: {resolved}"
        )


def _resolved(path: Path) -> Path:
    try:
        return Path(path).expanduser().resolve()
    except OSError:
        return Path(path).expanduser().absolute()


def _overlaps(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root) or root.is_relative_to(path)
