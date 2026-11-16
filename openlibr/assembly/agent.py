"""Compose the static AgentConfigBuilder for ordinary Agent construction."""

from __future__ import annotations

from pathlib import Path

from openlibr.agent import Agent, AgentConfigBuilder, EnvironmentPolicy, ModelConfig

from .execution import ExecutionPolicyAssembler
from .harness import HarnessAssembler, HarnessModelCatalog, HarnessOverrides
from .snapshot import ConfigSnapshot


class AgentConfiguration:
    """Own the Config-to-AgentConfig composition for one frozen snapshot."""

    def __init__(self, snapshot: ConfigSnapshot) -> None:
        self._snapshot = snapshot
        self._policies = ExecutionPolicyAssembler(snapshot)
        self._harness = HarnessAssembler(snapshot)
        self._catalog = HarnessModelCatalog()

    def builder(
        self, name: str | None = None, *, projectDirectory: Path | None = None,
        overrides: dict | None = None,
        environmentPolicy: EnvironmentPolicy | None = None,
    ) -> AgentConfigBuilder:
        selected = self._harness.select(name)
        overrides = (
            overrides if isinstance(overrides, HarnessOverrides)
            else HarnessOverrides(overrides)
        )
        workspace = self._snapshot.workspace(projectDirectory, overrides.options)
        policy = (
            environmentPolicy if environmentPolicy is not None
            else self._policies.assemble()
        )
        assembled = self._harness.assemble(
            selected, overrides, environmentPolicy=policy,
        )
        builder = AgentConfigBuilder()
        builder.paths.workspace(workspace)
        builder.paths.adapter(self._snapshot.directory / "agent")
        builder.exec.policy(policy)
        builder.environment.update(self._snapshot.commonEnvironment())
        builder.harness(assembled.config)
        model = assembled.model
        if model is not None:
            builder.model(model)
        return builder

    def create(
        self, name: str | None = None, *, projectDirectory: Path | None = None,
        overrides: dict | None = None,
        environmentPolicy: EnvironmentPolicy | None = None,
    ) -> Agent:
        return Agent(self.builder(
            name,
            projectDirectory=projectDirectory,
            overrides=overrides,
            environmentPolicy=environmentPolicy,
        ))

    def discover(self, name: str | None = None) -> list[ModelConfig]:
        return self._catalog.discover(self.builder(name))
