"""Convert application execution settings into an EnvironmentPolicy."""

from __future__ import annotations

from pathlib import Path

from openlibr.agent import EnvironmentPolicy, PathBinding

from .snapshot import ConfigSnapshot


class ExecutionPolicyAssembler:
    """Own the translation of executionEnvironment into an EnvironmentPolicy."""

    _allowed = frozenset({
        "mode", "backendExecutable", "workspaceAccess", "inheritEnvironment",
        "readOnlyPaths", "writablePaths", "bindings", "runtimePaths", "network",
        "persistSessions", "retainOnFailure",
    })

    def __init__(self, snapshot: ConfigSnapshot) -> None:
        self._snapshot = snapshot

    def assemble(self) -> EnvironmentPolicy:
        values = self._snapshot.executionEnvironment()
        if set(values) - self._allowed:
            raise ValueError(
                f"Unknown executionEnvironment settings: "
                f"{set(values) - self._allowed}"
            )
        for key in ("readOnlyPaths", "writablePaths"):
            values[key] = tuple(
                self._snapshot.resolvePath(path) for path in values[key]
            )
        # Preserve lexical system aliases (/bin, /lib) as guest destinations.
        values["runtimePaths"] = tuple(
            Path(path).expanduser() if Path(path).expanduser().is_absolute()
            else self._snapshot.directory / path
            for path in values["runtimePaths"]
        )
        values["inheritEnvironment"] = tuple(values["inheritEnvironment"])
        values["bindings"] = tuple(
            self._binding(value) for value in values["bindings"]
        )
        return EnvironmentPolicy(
            mode=values["mode"],
            backend_executable=values["backendExecutable"],
            temp_root=self._snapshot.getPath("temporary"),
            artifact_directory=self._snapshot.getPath("artifacts"),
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

    def _binding(self, binding: dict) -> PathBinding:
        if (
            not isinstance(binding, dict)
            or not {"source"} <= set(binding)
            or set(binding) - {"source", "target", "writable"}
        ):
            raise ValueError(
                "Bindings require source, optional target and writable"
            )
        if not isinstance(binding.get("writable", False), bool):
            raise ValueError("Binding writable must be boolean")
        return PathBinding(
            self._snapshot.resolvePath(binding["source"]),
            binding.get("target"),
            binding.get("writable", False),
        )
