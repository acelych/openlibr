"""Ordinary construction, not a factory hierarchy or a running service."""

from copy import deepcopy
from dataclasses import replace
import importlib.util
import os
from pathlib import Path
import sys
from typing import Iterable

import agent as agentPackage
from agent import Agent, ContextAssembler, EnvironmentPolicy, PathBinding

from .config import Config
from .prompts import composeStartup as _composePrompt


def environmentPolicyFromConfig(config: Config) -> EnvironmentPolicy:
    """Convert OpenLibr execution settings into an upstream build-time policy."""
    values = config.getExecutionEnvironment()
    allowed = {
        "mode", "backendExecutable", "workspaceAccess", "inheritEnvironment",
        "readOnlyPaths", "writablePaths", "bindings", "runtimePaths", "network",
        "persistSessions", "retainOnFailure",
    }
    if set(values) - allowed:
        raise ValueError(
            f"Unknown executionEnvironment settings: {set(values) - allowed}"
        )
    for key in ("readOnlyPaths", "writablePaths"):
        values[key] = tuple(config.resolvePath(path) for path in values[key])
    # Preserve lexical system aliases (/bin, /lib) as guest destinations.
    values["runtimePaths"] = tuple(
        Path(path).expanduser() if Path(path).expanduser().is_absolute()
        else config.configDirectory / path for path in values["runtimePaths"]
    )
    values["inheritEnvironment"] = tuple(values["inheritEnvironment"])
    mounts = []
    for binding in values["bindings"]:
        if (
            not isinstance(binding, dict)
            or not {"source"} <= set(binding)
            or set(binding) - {"source", "target", "writable"}
        ):
            raise ValueError("Bindings require source, optional target and writable")
        if not isinstance(binding.get("writable", False), bool):
            raise ValueError("Binding writable must be boolean")
        mounts.append(PathBinding(
            config.resolvePath(binding["source"]),
            binding.get("target"),
            binding.get("writable", False),
        ))
    values["bindings"] = tuple(mounts)
    return EnvironmentPolicy(
        tempRoot=config.getPath("temporary"),
        artifactDirectory=config.getPath("artifacts"),
        **values,
    )


def composeWorkflowStartup(template: str, data) -> str:
    """Adapt OpenLibr's business templates to the upstream composition callback."""
    return _composePrompt(
        data, finishOnly=data.get("finishOnly") is True, template=template,
    )


def clientPythonPath() -> str:
    """Return the package parents needed to run ``python -m openlibr``."""
    roots: list[Path] = []
    packages = (
        Path(__file__).resolve().parent,
        Path(agentPackage.__file__).resolve().parent,
        *_dependencyPackagePaths(),
    )
    for package in packages:
        parent = package.parent
        if parent not in roots:
            roots.append(parent)
    return os.pathsep.join(str(root) for root in roots)


def clientReadOnlyPaths() -> tuple[Path, ...]:
    """Declare the interpreter, its libraries and the two package resources.

    The upstream exec layer no longer projects Python or a source tree
    implicitly. Workflow Agents and chat calls that use the submission CLI must
    request these paths explicitly; a source checkout is not mounted whole.
    """
    candidates = (
        Path(sys.executable),
        Path(sys.executable).resolve(),
        Path(sys.base_prefix) / "lib",
        Path(sys.prefix) / "lib",
        Path(__file__).resolve().parent,
        Path(agentPackage.__file__).resolve().parent,
        *_dependencyPackagePaths(),
    )
    paths: list[Path] = []
    for path in candidates:
        if path.exists() and path not in paths:
            paths.append(path)
    return tuple(paths)


def createExecutor(
    config: Config, name: str | None = None, *, projectDirectory: Path | None = None,
    overrides: dict | None = None, registry=None,
    assembler: ContextAssembler | None = None, environmentPolicy: EnvironmentPolicy | None = None,
) -> Agent:
    if registry is None:
        from agent.harness.entry import registry
    snapshot = Config(config.configFile, config.toDict())
    descriptor = registry.get(name if name is not None else snapshot.defaultHarness)
    options = deepcopy(overrides or {})
    if not isinstance(options, dict):
        raise TypeError("Harness overrides must be a mapping")
    descriptor.validateOptions(options)
    settings, runtimeOverrides = _harnessSettings(
        snapshot, descriptor.name, projectDirectory, options,
    )
    policy = (
        environmentPolicy if environmentPolicy is not None
        else environmentPolicyFromConfig(snapshot)
    )
    projectDirectory = _effectiveProjectDirectory(
        descriptor.name, settings, runtimeOverrides, projectDirectory,
    )

    def buildRuntime():
        return descriptor.build(
            deepcopy(settings), projectDirectory, deepcopy(runtimeOverrides), policy,
        )

    return Agent(
        assembler=assembler if assembler is not None else ContextAssembler(),
        buildRuntime=buildRuntime,
    )


def _harnessSettings(
    config: Config, name: str, projectDirectory: Path | None, overrides: dict,
) -> tuple[dict, dict]:
    if name == "opencode":
        return _openCodeSettings(
            config, name, config.getHarnessSettings(name), projectDirectory, overrides,
        ), {}
    settings = deepcopy(config.getHarnessSettings(name))
    harnessEnvironment = settings.get("environment")
    if harnessEnvironment is None:
        harnessEnvironment = {}
    if not isinstance(harnessEnvironment, dict):
        raise ValueError(f"harnesses.{name}.environment must be an object")
    # Product settings are the lowest layer; common/name scopes override them.
    # Run-time overrides stay separate and product merge applies them last.
    settings["environment"] = deepcopy({
        **harnessEnvironment,
        **config.getEnvironment(name),
    })
    return settings, deepcopy(overrides)


def _dependencyPackagePaths() -> tuple[Path, ...]:
    """Return the installed PyYAML package and its optional backend resources."""
    import yaml

    paths: list[Path] = []
    for value in getattr(yaml, "__path__", ()):
        path = Path(value).resolve()
        if path.exists() and path not in paths:
            paths.append(path)
    for moduleName in ("yaml._yaml", "_yaml"):
        try:
            spec = importlib.util.find_spec(moduleName)
        except (ImportError, ValueError):
            spec = None
        if spec is None or spec.origin is None:
            continue
        path = Path(spec.origin).resolve()
        if path.name == "__init__.py":
            path = path.parent
        if path.exists() and path not in paths:
            paths.append(path)
    return tuple(paths)


def _effectiveProjectDirectory(
    name: str, settings: dict, overrides: dict, projectDirectory: Path | None,
) -> Path:
    """Freeze one final directory and make every build input agree.

    Priority is run overrides, explicit projectDirectory, product settings,
    then the construction cwd. Normalizing the winner into settings and
    overrides prevents a product from rejecting its own second assignment.
    """
    if name == "opencode":
        value = settings.get("workDirectory")
    else:
        value = overrides.get("workDirectory")
        if value is None:
            value = projectDirectory
        if value is None:
            value = settings.get("workDirectory")
        if value is None:
            value = Path.cwd()
        value = Path(value).expanduser().resolve()
        settings["workDirectory"] = value
        if "workDirectory" in overrides:
            overrides["workDirectory"] = value
    if value is None:
        value = Path.cwd()
        settings["workDirectory"] = value
    return Path(value).expanduser().resolve()


def openCodeNativePaths(
    config: Config, environment: dict[str, str] | None = None, name: str = "opencode",
    *, resolve: bool = True,
) -> tuple[Path | None, Path | None]:
    """Own the effective native config/database paths in one place."""
    values = config.getEnvironment(name) if environment is None else environment
    rawPaths = config.toDict()["paths"]
    nativeConfig = rawPaths.get("opencodeConfig")
    database = rawPaths.get("opencodeDatabase")
    override = values.get("OPENCODE_CONFIG")
    if override:
        nativeConfig = override
    override = values.get("OPENCODE_DB")
    if override:
        database = None if override == ":memory:" else override

    def anchored(value):
        if value is None:
            return None
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = config.configDirectory / path
        return path.resolve() if resolve else path

    return anchored(nativeConfig), anchored(database)


def _openCodeSettings(
    config: Config, name: str, baseSettings: dict,
    projectDirectory: Path | None, overrides: dict,
) -> dict:
    """Apply OpenLibr's configuration, path and environment priority rules."""
    settings = deepcopy(baseSettings)
    if "environment" in settings:
        raise ValueError(
            "harnesses.opencode.environment is not supported; use environment.opencode"
        )
    expected = {"executable", "model", "agent", "promptMode", "permissions"}
    unknown = set(settings) - expected
    if unknown:
        raise ValueError(f"Unknown harnesses.opencode settings: {sorted(unknown)}")
    if "executable" in settings and (
        not isinstance(settings["executable"], str) or not settings["executable"]
    ):
        raise ValueError("harnesses.opencode.executable must be a nonempty string")
    if settings.get("agent") is not None and (
        not isinstance(settings["agent"], str) or not settings["agent"]
    ):
        raise ValueError("harnesses.opencode.agent must be a nonempty string or null")
    if settings.get("model") is not None and not isinstance(settings["model"], str):
        raise ValueError("harnesses.opencode.model must be a string or null")
    overrideEnvironment = overrides.get("environment", {})
    if overrideEnvironment is None:
        overrideEnvironment = {}
    if not isinstance(overrideEnvironment, dict):
        raise TypeError("environment overrides must be a mapping")
    environment = {**config.getEnvironment(name), **overrideEnvironment}
    nativeConfig, database = openCodeNativePaths(config, environment, name)
    work = config.getPath("workDirectory")
    for variable in ("OPENCODE_CONFIG", "OPENCODE_DB", "PWD"):
        if variable in environment and not environment[variable]:
            raise ValueError(f"environment.opencode.{variable} must not be empty")
    if "PWD" in environment:
        work = config.resolvePath(environment["PWD"])
    settings.update({
        "configFile": nativeConfig,
        "database": database,
        "alwaysOnFile": config.getPath("opencodeAlwaysOn"),
        "workDirectory": (
            projectDirectory if projectDirectory is not None else work or Path.cwd()
        ),
        "environment": environment,
    })
    settings.update({key: value for key, value in overrides.items() if key != "environment"})
    for key in ("configFile", "alwaysOnFile", "database", "workDirectory"):
        if settings.get(key) is not None:
            settings[key] = Path(settings[key]).expanduser().resolve()
    return settings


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
) -> Agent:
    libraryRoot = _protectedRoot(config, protectedRoot)
    materials = _resolveMaterials(materialDirectories)
    policy = _workflowPolicy(config, libraryRoot, materials, taskDirectory)
    _assertWorkflowIsolation(
        config, libraryRoot, policy, materials,
        work=workDirectory, taskDirectory=taskDirectory,
    )
    return createExecutor(
        config, projectDirectory=workDirectory, environmentPolicy=policy,
        assembler=ContextAssembler(composeStartup=composeWorkflowStartup),
    )


def _workflowPolicy(
    config: Config, libraryRoot: Path, materials: tuple[Path, ...],
    taskDirectory: Path | None = None,
) -> EnvironmentPolicy:
    policy = environmentPolicyFromConfig(config)
    writablePaths = policy.writablePaths
    if taskDirectory is not None:
        writablePaths = (*writablePaths, taskDirectory)
    return replace(
        policy,
        protectedRoots=_protectedResources(config, libraryRoot),
        workspaceAccess="read-only",
        readOnlyPaths=(
            *policy.readOnlyPaths,
            *materials,
            *clientReadOnlyPaths(),
        ),
        writablePaths=writablePaths,
    )


def _protectedResources(config: Config, libraryRoot: Path) -> tuple[Path, ...]:
    """Host resources a workflow Agent must never see through a mount."""
    nativeConfig, database = openCodeNativePaths(config)
    roots = [
        libraryRoot,
        config.configFile,
        config.getPath("state"),
        config.getPath("logs"),
        config.getPath("artifacts"),
        nativeConfig,
        database,
    ]
    unique = []
    for root in roots:
        if root is None:
            continue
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
        _assertDisjoint("Artifact directory", policy.artifactDirectory, material)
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
