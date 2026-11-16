"""HTTP adaptation over the Agent-owned configuration boundary.

The service translates request shapes and errors into the LibView API.  All
directory resolution, schema v5 document handling, revisions, candidate
validation and model-cache aggregation belong to
:class:`openlibr.agent.AgentConfig`; this module only projects its public values
and maps failures to HTTP status codes.
"""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path

from openlibr.agent import (
    AgentConfig,
    AgentConfigConflict,
    AgentConfigRequestError,
    ModelConfig,
    ModelSpec,
)
from openlibr.assembly.harness import HarnessProducts
from openlibr.config import Config, ConfigBusyError

from ..monitor import ApiError
from ..runs import loadConfig
from .messages import MessageSanitizer


class AgentSettingsService:
    """Translate HTTP requests and errors around one Agent directory."""

    PATCH_SECTIONS = {"paths", "environment", "exec", "harness"}
    CREATE_SECTIONS = {"paths", "environment", "exec", "harness"}
    FIELD_NOTES = {
        "paths.workspace": (
            "Optional standalone-only setting in the advanced area; OpenLibr "
            "workflows always use their own work directory."
        ),
        "harness.provider.provider": (
            "Whether a provider is required and whether its id is fixed is "
            "declared by the selected harness; configure this id together with "
            "base_url when using a provider."
        ),
        "harness.provider.base_url": (
            "Required together with the Provider ID when a provider is "
            "configured; must be an absolute HTTP or HTTPS URL."
        ),
        "harness.provider.api_key_env": (
            "Optional environment variable name; credentials themselves are "
            "never saved."
        ),
    }

    def __init__(
        self, directory: str | Path | None = None,
        *, implementations: Mapping[str, type] | None = None,
        openLibrConfigPath: str | Path | None = None,
    ) -> None:
        self._directory = AgentConfig.adapterDirectory(directory)
        self._implementations = (
            HarnessProducts.mapping()
            if implementations is None else dict(implementations)
        )
        self._openLibrConfigPath = (
            None if openLibrConfigPath is None
            else Path(openLibrConfigPath).expanduser().resolve()
        )

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def configFile(self) -> Path:
        return AgentConfig.configPath(self._directory)

    @property
    def modelsFile(self) -> Path:
        return AgentConfig.modelsPath(self._directory)

    @property
    def contextDirectory(self) -> Path:
        return AgentConfig.contextDirectory(self._directory)

    @property
    def implementations(self) -> dict[str, type]:
        return dict(self._implementations)

    def load(self) -> AgentConfig:
        try:
            config = AgentConfig.open(
                self._directory, implementations=self._implementations,
            )
            config.toBuilder().build()
        except FileNotFoundError as error:
            raise ApiError(404, str(error)) from None
        except (ValueError, TypeError, KeyError) as error:
            raise ApiError(
                422, f"Agent configuration is invalid: {MessageSanitizer.sanitize(error)}",
            ) from None
        except OSError as error:
            raise ApiError(500, self._message(error)) from None
        return config

    def revision(self) -> str | None:
        try:
            revision = AgentConfig.revisionOf(self._directory)
        except (ValueError, TypeError) as error:
            raise ApiError(
                422, f"Agent configuration is invalid: {MessageSanitizer.sanitize(error)}",
            ) from None
        except OSError as error:
            raise ApiError(500, self._message(error)) from None
        return None if revision is None else str(revision)

    def view(self) -> dict:
        path = self.configFile
        contextsPath = self.contextDirectory
        try:
            config = self.load()
            revision = self.revision()
        except ApiError as error:
            if error.statusCode == 404:
                return self._view(
                    path, contextsPath, exists=False, revision=None,
                    writable=self._writable(), blockedReason=None,
                    values=None, redactedFields=[], harness=None,
                    models=self._modelView(None), problem=None,
                )
            return self._view(
                path, contextsPath, exists=True, revision=None,
                writable=False,
                blockedReason="The Agent configuration is invalid",
                values=None, redactedFields=[], harness=None,
                models=self._modelView(None),
                problem=MessageSanitizer.sanitize(error),
            )
        document, redactedFields = self._projection(config)
        harness = self._harnessView(config)
        try:
            cache = self._loadCache()
        except ApiError as error:
            models = self._modelView(None)
            models["reason"] = (
                "The Agent model cache is invalid: "
                f"{MessageSanitizer.sanitize(error)}"
            )
        else:
            models = self._modelView(cache)
        return self._view(
            path, contextsPath, exists=True, revision=revision,
            writable=self._writable(), blockedReason=None,
            values=document, redactedFields=redactedFields, harness=harness,
            models=models, problem=None,
        )

    def update(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise ApiError(400, "Request body must be a JSON object")
        unknown = set(body) - {"revision", "patch"}
        if unknown:
            raise ApiError(400, f"Unsupported request fields: {sorted(unknown)}")
        revision = body.get("revision")
        patch = body.get("patch")
        if not isinstance(revision, str) or not revision:
            raise ApiError(
                400,
                "revision must be the revision returned by GET agent settings",
            )
        if not isinstance(patch, dict):
            raise ApiError(400, "patch must be a JSON object")
        unknown = set(patch) - self.PATCH_SECTIONS
        if unknown:
            raise ApiError(
                400, f"Unsupported Agent configuration fields: {sorted(unknown)}",
            )
        path = self.configFile
        if not path.exists():
            raise ApiError(409, "The Agent configuration does not exist")
        try:
            with Config.lockFile(path):
                config = self.load()
                if str(config.revision) != revision:
                    raise ApiError(
                        409,
                        "The Agent configuration changed since it was read",
                    )
                self._saveCandidate(config, patch)
        except ApiError:
            raise
        except ConfigBusyError:
            raise ApiError(
                409, "The Agent configuration is being changed by another writer",
            ) from None
        except OSError as error:
            raise ApiError(500, self._message(error)) from None
        return self.view()

    def create(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise ApiError(400, "Request body must be a JSON object")
        unknown = set(body) - self.CREATE_SECTIONS
        if unknown:
            raise ApiError(
                400, f"Unsupported request fields: {sorted(unknown)}",
            )
        if self.revision() is not None:
            raise ApiError(409, "The Agent configuration already exists")
        directory = self._directory
        path = self.configFile
        rootExisted = directory.exists()
        lockPath = path.with_name(f".{path.name}.lock")
        lockExisted = lockPath.exists()
        configExisted = path.exists()
        removeConfig = False
        try:
            AgentConfig.ensureDirectory(directory)
            with Config.lockFile(path):
                if self.revision() is not None:
                    raise ApiError(409, "The Agent configuration already exists")
                removeConfig = not configExisted
                self._publishCreated(directory, body)
        except ApiError as error:
            self._cleanupFailedCreate(
                rootExisted=rootExisted,
                lockPath=lockPath,
                lockExisted=lockExisted,
                removeConfig=removeConfig,
                path=path,
            )
            raise error
        except ConfigBusyError:
            raise ApiError(
                409, "The Agent configuration is being changed by another writer",
            ) from None
        except OSError:
            self._cleanupFailedCreate(
                rootExisted=rootExisted,
                lockPath=lockPath,
                lockExisted=lockExisted,
                removeConfig=removeConfig,
                path=path,
            )
            raise
        return self.view()

    def models(self, *, refresh: bool = False) -> dict:
        if refresh:
            try:
                snapshot = self.load().refreshModels()
            except FileNotFoundError as error:
                raise ApiError(404, str(error)) from None
            except Exception as error:
                raise ApiError(
                    422,
                    f"Agent model discovery failed: {MessageSanitizer.sanitize(error)}",
                ) from None
        else:
            snapshot = self._loadCache()
        if snapshot is None:
            raise ApiError(
                422,
                "The Agent model cache has not been discovered yet; refresh it",
            )
        if snapshot.stale and not refresh:
            raise ApiError(
                409,
                "The Agent model cache is stale; refresh it before selecting a model",
            )
        return self._modelView(snapshot)

    def refreshModels(self) -> dict:
        return self.models(refresh=True)

    def cachedModels(self) -> ModelConfig | None:
        return self._loadCache()

    def requireFreshModels(self) -> ModelConfig:
        try:
            return AgentConfig.requireFreshModels(self._directory)
        except (FileNotFoundError, ValueError) as error:
            raise ApiError(
                422,
                "The Agent model cache is missing or stale; refresh it in the "
                f"Agent configuration area ({MessageSanitizer.sanitize(error)})",
            ) from None
        except OSError as error:
            raise ApiError(
                422,
                "The Agent model cache could not be read: "
                f"{MessageSanitizer.sanitize(error)}",
            ) from None

    def products(self) -> list[dict]:
        return AgentConfig.products(self._implementations)

    def contexts(self) -> list[str]:
        return AgentConfig.contexts(self._directory)

    def modelLabel(self, harness: str | None, model: ModelSpec) -> str:
        return AgentConfig.modelLabel(
            harness, model, self._implementations,
        )

    def protectedResources(self, config: Config) -> list[Path | None]:
        resources: list[Path | None] = [
            config.configFile,
            config.getPath("state"),
            config.getPath("logs"),
            config.getPath("temporary"),
            config.getPath("artifacts"),
            config.getPath("workDirectory"),
            self._directory,
        ]
        try:
            cfg = self.load()
        except ApiError as error:
            if error.statusCode == 404:
                return resources
            raise
        try:
            resources.extend(cfg.protectedPaths())
        except Exception as error:
            raise ApiError(
                422,
                f"Agent protected paths failed: {MessageSanitizer.sanitize(error)}",
            ) from None
        return resources

    def _saveCandidate(self, config: AgentConfig, patch: dict) -> None:
        try:
            AgentConfig.updateFrom(
                self._directory, patch,
                expectedRevision=config.revision,
                implementations=self._implementations,
                validateCandidate=self._validateOpenLibrDefaultModel,
            )
        except AgentConfigRequestError as error:
            raise ApiError(400, str(error)) from None
        except AgentConfigConflict as error:
            raise ApiError(409, str(error)) from None
        except (ValueError, TypeError, KeyError, OSError) as error:
            raise ApiError(
                422,
                "Agent configuration could not be saved: "
                f"{MessageSanitizer.sanitize(error)}",
            ) from None

    def _publishCreated(self, directory: Path, body: dict) -> None:
        try:
            AgentConfig.createFrom(
                directory, body, implementations=self._implementations,
                validateCandidate=self._validateOpenLibrDefaultModel,
            )
        except AgentConfigRequestError as error:
            raise ApiError(400, str(error)) from None
        except AgentConfigConflict as error:
            raise ApiError(409, str(error)) from None
        except (ValueError, TypeError, KeyError, OSError) as error:
            raise ApiError(
                422,
                "Agent configuration could not be created: "
                f"{MessageSanitizer.sanitize(error)}",
            ) from None

    def _validateOpenLibrDefaultModel(self, candidate: AgentConfig) -> None:
        path = self._openLibrConfigPath
        if path is None:
            return
        binding = loadConfig(path)
        if binding.error is not None:
            raise ApiError(
                422,
                "The OpenLibr default model cannot be validated: "
                f"{MessageSanitizer.sanitize(binding.error)}",
            )
        config = binding.config
        if config is None or config.model is None:
            return
        group = candidate.harness
        if group is None or group.impl is None:
            return
        try:
            model = group.impl.parseModel(config.model)
        except (ValueError, TypeError) as error:
            raise ApiError(
                422,
                "The OpenLibr default model is invalid: "
                f"{MessageSanitizer.sanitize(error)}",
            ) from None
        provider = group.provider
        if provider is not None and model.provider != provider.provider:
            raise ApiError(
                422,
                "The OpenLibr default model provider "
                f"{model.provider!r} does not match the configured Agent "
                f"provider {provider.provider!r}",
            )

    def _cleanupFailedCreate(
        self, *, rootExisted: bool, lockPath: Path, lockExisted: bool,
        removeConfig: bool, path: Path,
    ) -> None:
        if removeConfig:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        if not lockExisted:
            try:
                lockPath.unlink()
            except FileNotFoundError:
                pass
        if not rootExisted:
            try:
                self._directory.rmdir()
            except OSError:
                pass

    def _loadCache(self) -> ModelConfig | None:
        try:
            return AgentConfig.loadModels(self._directory)
        except Exception as error:
            raise ApiError(
                422,
                f"Agent model cache is invalid: {MessageSanitizer.sanitize(error)}",
            ) from None

    @staticmethod
    def _message(error: object) -> str:
        return MessageSanitizer.sanitize(error)

    def _view(
        self, path: Path, contextsPath: Path, *, exists: bool,
        revision: str | None, writable: bool, blockedReason: str | None,
        values: dict | None, redactedFields: list[str],
        harness: dict | None, models: dict, problem: str | None,
    ) -> dict:
        view = {
            "configPath": str(path),
            "contextsPath": str(contextsPath),
            "exists": exists,
            "revision": revision,
            "writable": writable,
            "blockedReason": blockedReason,
            "values": values,
            "redactedFields": redactedFields,
            "harness": harness,
            "models": models,
            "contexts": self.contexts(),
            "products": self.products(),
            "fieldNotes": dict(self.FIELD_NOTES),
        }
        if problem is not None:
            view["problem"] = problem
        return view

    def _harnessView(self, config: AgentConfig) -> dict | None:
        group = config.harness
        if group is None or group.impl is None:
            return None
        return {
            "name": group.impl.name,
            "executable": group.executable,
            "configFile": (
                None if group.config_file is None else str(group.config_file)
            ),
            "provider": (
                None if group.provider is None else {
                    "provider": group.provider.provider,
                    "base_url": group.provider.base_url,
                    "api_key_env": group.provider.api_key_env,
                }
            ),
            "options": sorted(group.options),
            "environment": sorted(group.environment),
        }

    def _projection(self, config: AgentConfig) -> tuple[dict, list[str]]:
        document = config.toDocument()
        fields: list[str] = []
        for name in document.get("environment", {}):
            fields.append(f"environment.{name}")
            document["environment"][name] = None
        harness = document.get("harness")
        if isinstance(harness, dict):
            for name in harness.get("environment", {}):
                fields.append(f"harness.environment.{name}")
                harness["environment"][name] = None
        return document, fields

    def _writable(self) -> bool:
        directory = self._directory
        try:
            if directory.exists():
                return os.access(directory, os.W_OK)
        except OSError:
            return False
        parent = directory
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        try:
            return parent.exists() and os.access(parent, os.W_OK)
        except OSError:
            return False

    def _modelView(
        self, snapshot: ModelConfig | None, *, models=None,
    ) -> dict:
        if snapshot is None:
            return {
                "harness": None,
                "available": False,
                "stale": True,
                "discoveredAt": None,
                "models": [],
                "entries": [],
                "reason": "The model cache has not been discovered yet",
            }
        selected = list(snapshot.specs if models is None else models)
        entries = [
            {
                "label": self.modelLabel(snapshot.harness, model),
                "provider": model.provider,
                "name": model.name,
                "reasoning": model.reasoning,
                "contextWindow": None,
            }
            for model in selected
        ]
        return {
            "harness": snapshot.harness,
            "available": bool(selected),
            "stale": snapshot.stale,
            "discoveredAt": snapshot.discoveredAt,
            "models": [entry["label"] for entry in entries],
            "entries": entries,
            "reason": (
                "The model cache is stale; refresh it before selecting a model"
                if snapshot.stale else None
            ),
        }
