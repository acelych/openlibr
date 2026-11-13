"""Ordinary construction, not a factory hierarchy or a running service."""

from copy import deepcopy
from dataclasses import replace
import importlib.util
import os
from pathlib import Path
import sys
from typing import Iterable

from openlibr import agent as agentPackage
from openlibr.agent import (
    Agent,
    AgentConfigBuilder,
    EnvironmentPolicy,
    GatewayConfig,
    Harness,
    HarnessConfig,
    ModelConfig,
    PathBinding,
)

from .config import Config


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
        mode=values["mode"],
        backend_executable=values["backendExecutable"],
        temp_root=config.getPath("temporary"),
        artifact_directory=config.getPath("artifacts"),
        workspace_access=values["workspaceAccess"],
        inherit_environment=values["inheritEnvironment"],
        read_only_paths=values["readOnlyPaths"],
        writable_paths=values["writablePaths"],
        bindings=values["bindings"],
        runtime_paths=values["runtimePaths"],
        network=values["network"],
        persist_sessions=values["persistSessions"],
        retain_on_failure=values["retainOnFailure"],
    )


def clientPythonPath() -> str:
    """Return the package parents needed to run ``python -m openlibr``."""
    roots: list[Path] = []
    packages = (
        Path(__file__).resolve().parent,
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
    implicitly. Workflow Agents that use the task CLI must request these paths
    explicitly; a source checkout is not mounted whole.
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


def _agentConfigBuilder(
    config: Config, name: str | None = None, *, projectDirectory: Path | None = None,
    overrides: dict | None = None, environmentPolicy: EnvironmentPolicy | None = None,
) -> AgentConfigBuilder:
    """Assemble the static Agent configuration shared by all constructors."""
    snapshot = Config(config.configFile, config.toDict())
    selected = name if name is not None else snapshot.defaultHarness
    rawGroups = snapshot.toDict()["harnesses"]
    if selected not in rawGroups:
        raise ValueError(f"Unknown harness: {selected}")
    options = deepcopy(overrides or {})
    if not isinstance(options, dict):
        raise TypeError("Harness overrides must be a mapping")
    overrideEnvironment = options.get("environment", {})
    if overrideEnvironment is None:
        overrideEnvironment = {}
    if not isinstance(overrideEnvironment, dict):
        raise TypeError("environment overrides must be a mapping")

    explicit = snapshot.getPath("workDirectory")
    if projectDirectory is not None:
        workspace = projectDirectory
    elif "workDirectory" in options:
        workspace = options["workDirectory"]
    elif explicit is not None:
        workspace = explicit
    else:
        workspace = Path.cwd()
    workspace = Path(workspace).expanduser().resolve()

    environment = {**snapshot.toDict()["environment"].get("common", {})}
    policy = (
        environmentPolicy if environmentPolicy is not None
        else environmentPolicyFromConfig(snapshot)
    )
    harness = _harnessConfig(
        snapshot, selected, options, overrideEnvironment,
    )
    staticHarness, model = harness
    builder = AgentConfigBuilder()
    builder.paths.workspace(workspace)
    builder.paths.adapter(snapshot.configDirectory / "agent")
    builder.exec.policy(policy)
    builder.environment.update(environment)
    builder.harness(staticHarness)
    if model is not None:
        builder.model(_modelConfig(model, selected))
    return builder


def createExecutor(
    config: Config, name: str | None = None, *, projectDirectory: Path | None = None,
    overrides: dict | None = None, environmentPolicy: EnvironmentPolicy | None = None,
) -> Agent:
    return Agent(_agentConfigBuilder(
        config, name,
        projectDirectory=projectDirectory,
        overrides=overrides,
        environmentPolicy=environmentPolicy,
    ))


def listHarnessModels(
    config: Config, name: str | None = None,
) -> list[ModelConfig]:
    """Discover one harness catalog through the same static configuration.

    The harness is opened without constructing an Agent. Its configured model
    is set before discovery so the OpenCode gateway overlay can be applied.
    Discovery errors are raised unchanged for the caller to classify.
    """
    builder = _agentConfigBuilder(config, name)
    cfg = builder.build()
    harness = Harness.resolve(cfg.harness.name)(cfg)
    return harness.listModels()


def _modelConfig(value: object, harness: str) -> ModelConfig:
    """Resolve a downstream model selector for the selected harness.

    Native catalog entries use the harness name as provider and keep the
    provider's model id intact; OpenCode uses a provider/name selector.
    """
    if not isinstance(value, str) or not value:
        raise ValueError("model must be a nonempty string")
    if harness == "native":
        provider, name = harness, value
    else:
        if "/" not in value:
            raise ValueError("model must use provider/name")
        provider, name = value.split("/", 1)
    if not provider or not name:
        raise ValueError("model must use provider/name")
    return ModelConfig(provider, name)


def _harnessConfig(
    config: Config, selected: str, overrides: dict,
    overrideEnvironment: dict,
) -> tuple[HarnessConfig, str | None]:
    """Translate the selected application harness group."""
    document = config.toDict()
    environments = document["environment"]
    settings = deepcopy(document["harnesses"][selected])
    environment = {
        **environments.get(selected, {}),
        **overrideEnvironment,
    }
    model = settings.get("model")
    executable = settings.get("executable")
    configFile = settings.get("config_file")
    if configFile is not None:
        configFile = Path(configFile).expanduser()
        if not configFile.is_absolute():
            configFile = config.configDirectory / configFile
        configFile = configFile.resolve()
    gateway = gatewayValue(settings.get("gateway"))
    fixed = {
        "model", "environment", "workDirectory",
        "executable", "config_file", "gateway",
    }
    options = {
        key: value for key, value in settings.items()
        if key not in fixed
    }
    if selected == "opencode":
        if "config_file" in settings:
            raise ValueError(
                "opencode config_file must use paths.opencodeConfig"
            )
        if "environment" in settings or "workDirectory" in settings:
            raise ValueError(
                "opencode environment/workDirectory must use their dedicated mappings"
            )
        pathEnvironment = {**environments.get("common", {}), **environment}
        nativeConfig, database = openCodeNativePaths(
            config, pathEnvironment, selected,
        )
        if "database" in options:
            raise ValueError("opencode database must use paths.opencodeDatabase")
        if "alwaysOnFile" in options:
            raise ValueError("opencode alwaysOnFile must use paths.opencodeAlwaysOn")
        configFile = nativeConfig
        alwaysOn = config.getPath("opencodeAlwaysOn")
        options.update({
            "database": database,
            "alwaysOnFile": alwaysOn,
        })
    elif selected == "native":
        if "environment" in settings or "workDirectory" in settings:
            raise ValueError(
                "native environment/workDirectory must use their dedicated mappings"
            )
    if "config_file" in overrides:
        raise ValueError("config_file is not a supported override")
    if "database" in overrides or "alwaysOnFile" in overrides:
        raise ValueError("database/alwaysOnFile must use paths mappings")
    if "model" in overrides:
        model = overrides["model"]
    if "executable" in overrides:
        executable = overrides["executable"]
    if "gateway" in overrides:
        gateway = gatewayValue(overrides["gateway"])
    for key, value in overrides.items():
        if key in fixed:
            continue
        options[key] = value

    return HarnessConfig(
        selected,
        {key: _optionValue(value) for key, value in options.items()},
        executable=executable,
        gateway=gateway,
        config_file=configFile,
        environment=environment,
    ), model


def gatewayValue(value):
    """Accept a configured gateway object or a bare base URL string."""
    if value is None:
        return None
    if isinstance(value, GatewayConfig):
        return value
    if isinstance(value, str):
        return GatewayConfig(value)
    if not isinstance(value, dict):
        raise ValueError("gateway must be an object or URL string")
    allowed = {"base_url", "api_key_env"}
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"Unknown gateway keys: {sorted(unknown)}")
    baseUrl = value.get("base_url")
    if baseUrl is None:
        raise ValueError("gateway.base_url is required")
    return GatewayConfig(baseUrl, value.get("api_key_env"))


def _optionValue(value):
    """Convert configuration paths into the JSON values harness options accept."""
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, list):
        return [_optionValue(item) for item in value]
    if isinstance(value, dict):
        return {key: _optionValue(item) for key, item in value.items()}
    return value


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


def validateWorkflowResources(
    config: Config,
    materialPaths: Iterable[Path] = (),
    protectedRoot: Path | None = None,
) -> None:
    libraryRoot = _protectedRoot(config, protectedRoot)
    materials = _resolveMaterials(materialPaths)
    _assertWorkflowIsolation(
        config, libraryRoot, _workflowPolicy(config, libraryRoot, materials), materials,
    )


def createWorkflowExecutor(
    config: Config,
    workDirectory: Path,
    materialPaths: Iterable[Path] = (),
    taskDirectory: Path | None = None,
    protectedRoot: Path | None = None,
) -> Agent:
    libraryRoot = _protectedRoot(config, protectedRoot)
    materials = _resolveMaterials(materialPaths)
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
    policy = environmentPolicyFromConfig(config)
    writablePaths = policy.writable_paths
    if taskDirectory is not None:
        writablePaths = (*writablePaths, taskDirectory)
    return replace(
        policy,
        protected_roots=_protectedResources(config, libraryRoot),
        workspace_access="read-only",
        read_only_paths=(
            *policy.read_only_paths,
            *materials,
            *clientReadOnlyPaths(),
        ),
        writable_paths=writablePaths,
    )


def _protectedResources(config: Config, libraryRoot: Path) -> tuple[Path, ...]:
    """Host resources a workflow Agent must never see through a mount."""
    nativeConfig, database = openCodeNativePaths(config)
    roots = [
        libraryRoot,
        config.configFile,
        config.configDirectory / "agent",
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


def _resolveMaterials(materialPaths: Iterable[Path]) -> tuple[Path, ...]:
    return tuple(Path(path).expanduser().resolve() for path in materialPaths)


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
    roots = policy.protected_roots or (libraryRoot,)
    for name, value in config.toDict()["paths"].items():
        if name == "library" or value is None:
            continue
        _assertOutside("paths." + name, config.resolvePath(value), libraryRoot)
    for path in policy.read_only_paths:
        _assertOutsideRoots("readOnlyPaths entry", path, roots, libraryRoot)
    for path in policy.writable_paths:
        _assertOutsideRoots("writablePaths entry", path, roots, libraryRoot)
    for path in policy.runtime_paths:
        _assertOutsideRoots("runtimePaths entry", path, roots, libraryRoot)
    _assertOutsideRoots("Temporary directory", policy.temp_root, roots, libraryRoot)
    for binding in policy.bindings:
        _assertOutsideRoots("binding source", binding.source, roots, libraryRoot)
        target = _bindingTarget(binding.target, work, policy.temp_root)
        if target is not None:
            _assertOutsideRoots("binding target", target, roots, libraryRoot)
    for material in materials:
        _assertOutsideRoots("Material path", material, roots, libraryRoot)
        _assertNotWithin("Temporary directory", policy.temp_root, material)
        _assertDisjoint("Artifact directory", policy.artifact_directory, material)
        for path in policy.writable_paths:
            _assertDisjoint("Writable path", path, material)
        for binding in policy.bindings:
            if not binding.writable:
                continue
            _assertDisjoint("Writable binding source", binding.source, material)
            target = _bindingTarget(binding.target, work, policy.temp_root)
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
