"""Document codecs for Agent-owned configuration values.

This module only translates between persisted JSON documents and the frozen
value objects in :mod:`openlibr.agent.utils.config`. It owns no directory,
revision check or file I/O; those lifecycle rules stay with ``AgentConfig``,
and the ``models.json`` cache document is owned by ``ModelConfig``.
"""

from __future__ import annotations

from collections.abc import Mapping

from .config import (
    AgentConfig,
    HarnessConfig,
    ModelEntry,
    ProviderConfig,
    ProviderEntry,
)


class AgentConfigCodec:
    """Translate one AgentConfig value to and from its JSON document."""

    TOP_LEVEL = frozenset({"provider_config", "revision"})
    PROVIDER_KEYS = frozenset({"gateway", "api_key", "models"})
    MODEL_KEYS = frozenset({"name", "reasoning", "context_window", "max_tokens"})

    @classmethod
    def encode(cls, config: AgentConfig, revision: int) -> dict[str, object]:
        return {
            "provider_config": cls.providerConfigDocument(
                config.provider_config,
            ),
            "revision": revision,
        }

    @classmethod
    def providerConfigDocument(cls, config: ProviderConfig) -> dict[str, object]:
        return {
            name: cls._providerDocument(entry)
            for name, entry in config.providers.items()
        }

    @classmethod
    def _providerDocument(cls, entry: ProviderEntry) -> dict[str, object]:
        return {
            "gateway": entry.gateway,
            "api_key": entry.api_key,
            "models": [cls._modelDocument(model) for model in entry.models],
        }

    @staticmethod
    def _modelDocument(model: ModelEntry) -> dict[str, object]:
        document: dict[str, object] = {"name": model.name}
        if model.reasoning is not None:
            document["reasoning"] = model.reasoning
        if model.context_window is not None:
            document["context_window"] = model.context_window
        if model.max_tokens is not None:
            document["max_tokens"] = model.max_tokens
        return document

    @classmethod
    def decode(
        cls, document: Mapping[str, object], *, impl: type | None = None,
        implementations: Mapping[str, type] | None = None,
    ) -> AgentConfig:
        if not isinstance(document, Mapping):
            raise ValueError("Configuration document must be a mapping")
        unknown = set(document) - cls.TOP_LEVEL
        if unknown:
            raise ValueError(f"Unknown configuration keys: {sorted(unknown)}")
        missing = cls.TOP_LEVEL - set(document)
        if missing:
            raise ValueError(f"Missing configuration keys: {sorted(missing)}")

        revision = document.get("revision")
        if type(revision) is not int or revision < 0:
            raise ValueError("Configuration revision must be a nonnegative integer")

        if impl is not None and not isinstance(impl, type):
            raise ValueError("Configuration harness impl must be a type")
        harness = None if impl is None else HarnessConfig(impl)
        providerConfig = cls.providerConfigFromDocument(
            document.get("provider_config"), "provider_config",
        )
        return AgentConfig(harness, providerConfig, revision)

    @classmethod
    def providerConfigFromDocument(
        cls, value: object, label: str,
    ) -> ProviderConfig:
        if value is None:
            return ProviderConfig()
        document = cls._requireMapping(value, label)
        providers: dict[str, ProviderEntry] = {}
        for name, raw in document.items():
            validatedName = ProviderConfig.validateName(name)
            if validatedName in providers:
                raise ValueError(
                    f"Duplicate provider name in {label}: {validatedName}"
                )
            providers[validatedName] = cls._providerFromDocument(
                raw, f"{label}.{validatedName}",
            )
        return ProviderConfig(providers)

    @classmethod
    def _providerFromDocument(
        cls, value: object, label: str,
    ) -> ProviderEntry:
        document = cls._requireMapping(value, label)
        unknown = set(document) - cls.PROVIDER_KEYS
        if unknown:
            raise ValueError(
                f"Unknown provider keys for {label}: {sorted(unknown)}"
            )
        if "gateway" not in document:
            raise ValueError(f"Configuration {label}.gateway is required")
        if "api_key" not in document:
            raise ValueError(f"Configuration {label}.api_key is required")
        rawModels = document.get("models", [])
        if not isinstance(rawModels, list):
            raise ValueError(f"Configuration {label}.models must be a list")
        models = tuple(
            cls._modelFromDocument(item, f"{label}.models[{index}]")
            for index, item in enumerate(rawModels)
        )
        return ProviderEntry(
            cls._text(document.get("gateway"), f"{label}.gateway"),
            cls._text(document.get("api_key"), f"{label}.api_key"),
            models,
        )

    @classmethod
    def _modelFromDocument(
        cls, value: object, label: str,
    ) -> ModelEntry:
        document = cls._requireMapping(value, label)
        unknown = set(document) - cls.MODEL_KEYS
        if unknown:
            raise ValueError(
                f"Unknown model keys for {label}: {sorted(unknown)}"
            )
        if "name" not in document:
            raise ValueError(f"Configuration {label}.name is required")
        return ModelEntry(
            cls._text(document.get("name"), f"{label}.name"),
            cls._optionalText(document.get("reasoning"), f"{label}.reasoning"),
            cls._optionalInteger(
                document.get("context_window"), f"{label}.context_window",
            ),
            cls._optionalInteger(
                document.get("max_tokens"), f"{label}.max_tokens",
            ),
        )

    @staticmethod
    def _requireMapping(value: object, label: str) -> dict:
        if not isinstance(value, Mapping):
            raise ValueError(f"Configuration {label} must be a mapping")
        return dict(value)

    @staticmethod
    def _text(value: object, label: str) -> str:
        if not isinstance(value, str) or not value:
            raise ValueError(f"Configuration {label} must be a nonempty string")
        return value

    @classmethod
    def _optionalText(cls, value: object, label: str) -> str | None:
        if value is None:
            return None
        return cls._text(value, label)

    @staticmethod
    def _optionalInteger(value: object, label: str) -> int | None:
        if value is None:
            return None
        if type(value) is not int or value <= 0:
            raise ValueError(
                f"Configuration {label} must be a positive integer or null"
            )
        return value
