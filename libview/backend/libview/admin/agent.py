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
    EnvConfig,
    Harness,
    HarnessProducts,
    ModelConfig,
    ModelSpec,
)
from openlibr.config import Config, ConfigBusyError

from ..monitor import ApiError
from ..runs import loadConfig
from .messages import MessageSanitizer


class AgentSettingsService:
    """Translate HTTP requests and errors around one Agent directory."""

    PATCH_SECTIONS = {"provider_config"}
    CREATE_SECTIONS = {"provider_config"}
    FIELD_NOTES = {
        "provider_config": (
            "Providers are keyed by provider name and each entry requires a "
            "gateway URL and API key; models are listed inside the provider."
        ),
        "provider_config.*.gateway": (
            "Required absolute HTTP or HTTPS gateway URL."
        ),
        "provider_config.*.api_key": (
            "Required API key for the provider gateway."
        ),
        "provider_config.*.models[].name": (
            "Required model id; reasoning, context_window and max_tokens are "
            "optional."
        ),
    }

    def __init__(
        self, directory: str | Path | None = None,
        *, implementations: Mapping[str, type] | None = None,
        openLibrConfigPath: str | Path | None = None,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        self._directory = AgentConfig.adapterDirectory(directory)
        self._implementations = (
            HarnessProducts.mapping()
            if implementations is None else dict(implementations)
        )
        self._open_libr_config_path = (
            None if openLibrConfigPath is None
            else Path(openLibrConfigPath).expanduser().resolve()
        )
        self._environment = {} if environment is None else dict(environment)

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def configFile(self) -> Path:
        return self._directory / AgentConfig.CONFIG_FILENAME

    @property
    def modelsFile(self) -> Path:
        return self._directory / AgentConfig.MODELS_FILENAME

    @property
    def contextDirectory(self) -> Path:
        return self._directory / AgentConfig.CONTEXTS_DIRECTORY

    @property
    def implementations(self) -> dict[str, type]:
        return dict(self._implementations)

    def withEnvironment(self, config: AgentConfig) -> AgentConfig:
        """Return the static management view with this service's environment.

        Building the derived view is the single static validation for checks;
        callers must not validate the loaded configuration again.
        """
        builder = config.toBuilder()
        builder.env.mode("host")
        builder.env.env_vals.update(self._environment)
        return builder.build()

    def load(self, *, validate: bool = True) -> AgentConfig:
        """Load the persisted configuration, validating without rebuilding it.

        ``validate=False`` is for management paths that validate a derived
        static view or candidate themselves, so the same adapter checks do not
        run twice.
        """
        try:
            impl = self._selectedImplementation()
            config = AgentConfig.open(self._directory, impl=impl)
            if impl is not None and validate:
                Harness.validate(config)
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
        try:
            config = self.load()
            revision = self.revision()
        except ApiError as error:
            selected = self._selectedHarnessView()
            if error.status_code == 404:
                return self._view(
                    self.configFile, self.contextDirectory,
                    exists=False, revision=None,
                    writable=self._writable(), blockedReason=None,
                    values=None, redactedFields=[], harness=selected,
                    models=self._modelView(None), problem=None,
                )
            if error.status_code >= 500:
                raise
            return self._view(
                self.configFile, self.contextDirectory,
                exists=True, revision=None,
                writable=False,
                blockedReason="The Agent configuration is invalid",
                values=None, redactedFields=[], harness=selected,
                models=self._modelView(None),
                problem=MessageSanitizer.sanitize(error),
            )
        path = config.configPath()
        contextsPath = config.contextDirectory()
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
            problem = self.modelCacheProblem(
                cache, config, requireSelectedModel=True,
            )
            models = (
                self._modelView(cache)
                if cache is None or problem is None
                else self._unavailableModelView(cache, problem)
            )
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
                config = self.load(validate=False)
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
        self._requireImplementation()
        directory = self._directory
        path = self.configFile
        rootExisted = directory.exists()
        lockPath = path.with_name(f".{path.name}.lock")
        lockExisted = lockPath.exists()
        configExisted = path.exists()
        removeConfig = False
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(directory, 0o700)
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
                config = self.load(validate=False)
                self._requireImplementation()
                snapshot = config.refreshModels(
                    env=EnvConfig(env_vals=self._environment),
                )
            except FileNotFoundError as error:
                raise ApiError(404, str(error)) from None
            except Exception as error:
                raise ApiError(
                    422,
                    f"Agent model discovery failed: {MessageSanitizer.sanitize(error)}",
                ) from None
            problem = self.modelCacheProblem(snapshot, config)
            if problem is not None:
                raise ApiError(409, problem)
            return self._modelView(snapshot)
        snapshot = self._loadCache()
        if snapshot is None:
            raise ApiError(
                422,
                "The Agent model cache has not been discovered yet; refresh it",
            )
        try:
            config = self.load()
        except ApiError as error:
            raise ApiError(
                422,
                "The Agent model cache cannot be attributed to the selected "
                f"harness: {MessageSanitizer.sanitize(error.message)}",
            ) from None
        problem = self.modelCacheProblem(snapshot, config)
        if problem is not None:
            status = (
                409 if snapshot.stale
                or self.selectedHarnessName(config) is not None else 422
            )
            raise ApiError(status, problem)
        return self._modelView(snapshot)

    def refreshModels(self) -> dict:
        return self.models(refresh=True)

    def cachedModels(self) -> ModelConfig | None:
        return self._loadCache()

    @staticmethod
    def selectedHarnessName(config: AgentConfig | None) -> str | None:
        if config is None:
            return None
        group = config.harness
        if group is None or group.impl is None:
            return None
        return group.impl.name

    def _currentDefaultModel(
        self, config: AgentConfig | None,
    ) -> tuple[ModelSpec | None, str | None]:
        path = self._open_libr_config_path
        if path is None or config is None:
            return None, None
        binding = loadConfig(path, implementations=self._implementations)
        if binding.error is not None:
            return None, (
                "The OpenLibr default model cannot be verified: "
                f"{MessageSanitizer.sanitize(binding.error)}"
            )
        if binding.config is None or binding.config.model is None:
            return None, None
        group = config.harness
        if group is None or group.impl is None:
            return None, None
        try:
            return group.impl.parseModel(binding.config.model), None
        except (ValueError, TypeError) as error:
            return None, (
                "The OpenLibr default model is invalid: "
                f"{MessageSanitizer.sanitize(error)}"
            )

    def _cacheContainsModel(
        self, snapshot: ModelConfig, config: AgentConfig, model: ModelSpec,
    ) -> bool:
        group = config.harness
        if group is None or group.impl is None:
            return False
        target = group.impl.modelSelector(model)
        return any(
            self.modelSelector(snapshot.harness, spec) == target
            for spec in snapshot.specs
        )

    def modelCacheProblem(
        self, snapshot: ModelConfig | None, config: AgentConfig | None, *,
        requireSelectedModel: bool = False,
    ) -> str | None:
        if snapshot is None:
            return "The Agent model cache has not been discovered yet; refresh it"
        if snapshot.stale:
            return "The Agent model cache is stale; refresh it before selecting a model"
        harness = self.selectedHarnessName(config)
        if harness is None:
            return (
                "The Agent configuration does not select a harness; the model "
                "cache cannot be used"
            )
        if snapshot.harness != harness:
            return (
                "The Agent model cache was discovered for "
                f"{snapshot.harness!r}, not {harness!r}; refresh it in the "
                "Agent configuration area"
            )
        if not requireSelectedModel:
            return None
        model, problem = self._currentDefaultModel(config)
        if problem is not None:
            return problem
        if model is None:
            return None
        if not self._cacheContainsModel(snapshot, config, model):
            return (
                "The OpenLibr default model "
                f"{model.provider}/{model.name} is not in the Agent model "
                "cache; refresh the cache or choose a cached model"
            )
        return None

    def requireFreshModels(self, config: AgentConfig | None = None) -> ModelConfig:
        try:
            snapshot = AgentConfig.loadFrom(self._directory).requireFreshModels()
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
        problem = self.modelCacheProblem(snapshot, config)
        if problem is not None:
            raise ApiError(422, problem)
        return snapshot

    def products(self) -> list[dict]:
        return AgentConfig.products(self._implementations)

    def contexts(self) -> list[str]:
        try:
            return AgentConfig.loadFrom(self._directory).contexts()
        except FileNotFoundError:
            return []
        except (ValueError, TypeError):
            return []

    def modelSelector(self, harness: str | None, model: ModelSpec) -> str:
        return AgentConfig.modelSelector(
            harness, model, self._implementations,
        )

    def modelLabel(self, harness: str | None, model: ModelSpec) -> str:
        return AgentConfig.modelLabel(
            harness, model, self._implementations,
        )

    def _saveCandidate(self, config: AgentConfig, patch: dict) -> None:
        try:
            AgentConfig.updateFrom(
                self._directory, patch,
                expectedRevision=config.revision,
                impl=self._requireImplementation(),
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
                directory, body,
                impl=self._requireImplementation(),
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
        path = self._open_libr_config_path
        if path is None:
            return
        binding = loadConfig(path, implementations=self._implementations)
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
        providers = candidate.provider_config.providers
        if providers and model.provider not in providers:
            raise ApiError(
                422,
                "The OpenLibr default model provider "
                f"{model.provider!r} is not a configured Agent provider; "
                f"configured providers are {sorted(providers)}",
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

    def _requireImplementation(self) -> type:
        impl = self._selectedImplementation()
        if impl is None:
            raise ApiError(
                422,
                "Harness impl must be selected in the OpenLibr configuration "
                "before using the Agent configuration",
            )
        return impl

    def _selectedImplementation(self) -> type | None:
        path = self._open_libr_config_path
        if path is None:
            return None
        binding = loadConfig(path, implementations=self._implementations)
        if binding.error is not None or binding.config is None:
            return None
        name = binding.config.harness
        if name is None:
            return None
        return self._implementations.get(name)

    def _loadCache(self) -> ModelConfig | None:
        try:
            return AgentConfig.loadFrom(self._directory).loadModels()
        except FileNotFoundError:
            return None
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
            return self._selectedHarnessView()
        return {"name": group.impl.name}

    def _selectedHarnessView(self) -> dict | None:
        impl = self._selectedImplementation()
        return None if impl is None else {"name": impl.name}

    def _projection(self, config: AgentConfig) -> tuple[dict, list[str]]:
        providers: dict[str, dict] = {}
        for name, entry in config.provider_config.providers.items():
            models = []
            for model in entry.models:
                projected = {"name": model.name}
                if model.reasoning is not None:
                    projected["reasoning"] = model.reasoning
                if model.context_window is not None:
                    projected["context_window"] = model.context_window
                if model.max_tokens is not None:
                    projected["max_tokens"] = model.max_tokens
                models.append(projected)
            providers[name] = {
                "gateway": entry.gateway,
                "api_key": entry.api_key,
                "models": models,
            }
        return {
            "provider_config": providers,
            "revision": config.revision,
        }, []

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

    def _unavailableModelView(
        self, snapshot: ModelConfig, problem: str,
    ) -> dict:
        return {
            "harness": snapshot.harness,
            "available": False,
            "stale": snapshot.stale,
            "discoveredAt": snapshot.discoveredAt,
            "models": [],
            "entries": [],
            "reason": problem,
        }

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
                "selector": self.modelSelector(snapshot.harness, model),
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
