"""HTTP projection and request adaptation for Agent configuration."""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path

from openlibr.agent import AgentConfigBuilder, AgentConfigConflict, AgentConfigRequestError, HarnessProducts, ModelConfig

from ..monitor import ApiError
from ..runs import loadConfig
from .messages import MessageSanitizer


class AgentSettingsService:
    """Adapt the Builder and model cache to the management HTTP contract."""

    FIELD_NOTES = {
        "provider_config": "Providers are keyed by name; gateway and API key are required.",
        "provider_config.*.gateway": "Required absolute HTTP or HTTPS gateway URL.",
        "provider_config.*.api_key": "Required API key for the provider gateway.",
        "provider_config.*.models[].name": "Required model id; reasoning, context_window and max_tokens are optional.",
    }

    def __init__(self, directory: str | Path | None = None, *, implementations: Mapping[str, type] | None = None, openLibrConfigPath: str | Path | None = None, environment: Mapping[str, str] | None = None) -> None:
        environment = os.environ if environment is None else environment
        root = directory if directory is not None else environment.get("OPENLIBR_AGENT_DIR") or None
        self._directory = AgentConfigBuilder.adapterDirectory(root)
        self._implementations = HarnessProducts.mapping() if implementations is None else dict(implementations)
        self._open_libr_config_path = None if openLibrConfigPath is None else Path(openLibrConfigPath)

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def configFile(self) -> Path:
        return self.directory / AgentConfigBuilder.CONFIG_FILENAME

    @property
    def modelsFile(self) -> Path:
        return self.directory / AgentConfigBuilder.MODELS_FILENAME

    @property
    def contextDirectory(self) -> Path:
        return self.directory / AgentConfigBuilder.CONTEXTS_DIRECTORY

    @property
    def implementations(self) -> dict[str, type]:
        return dict(self._implementations)

    def _business(self):
        if self._open_libr_config_path is None:
            return None
        binding = loadConfig(self._open_libr_config_path, implementations=self._implementations)
        if binding.error is not None:
            raise ApiError(422, "OpenLibr configuration is invalid: " + MessageSanitizer.sanitize(binding.error))
        return binding.config

    def _implementation(self, business):
        return None if business is None else self._implementations.get(business.harness)

    def load(self, *, impl=None) -> AgentConfigBuilder:
        try:
            return AgentConfigBuilder.loadFrom(self.directory, impl=impl)
        except FileNotFoundError as error:
            raise ApiError(404, "Agent configuration is missing") from None
        except (ValueError, TypeError, KeyError) as error:
            raise ApiError(422, "Agent configuration is invalid: " + MessageSanitizer.sanitize(error)) from None
        except OSError as error:
            raise ApiError(500, "Agent configuration could not be read") from None

    def validateModel(self, builder: AgentConfigBuilder, impl: type, selector: str | None) -> None:
        if selector is None:
            return
        model = impl.parseModel(selector)
        providers = builder.provider_config.providers
        if providers and model.provider not in providers:
            raise ValueError("The selected model provider is not configured")
        candidate = AgentConfigBuilder(builder)
        candidate.model(model)
        candidate.validate()

    def view(self) -> dict:
        business = self._business()
        impl = self._implementation(business)
        try:
            builder = self.load(impl=impl)
        except ApiError as error:
            if error.status_code >= 500:
                raise
            missing = error.status_code == 404
            return self._view(None, impl, missing=missing, problem=None if missing else error.message)
        return self._view(builder, impl)

    def _view(self, builder, impl, *, missing=False, problem=None, published=False) -> dict:
        try:
            models = self._modelsView(builder, impl)
        except ApiError:
            if not published:
                raise
            models = self._modelsView(None, impl, reason="Model cache could not be read after publication")
        try:
            contexts = self.contexts()
        except ApiError:
            if not published:
                raise
            contexts = []
        view = {
            "configPath": str(self.configFile if builder is None else builder.directory() / AgentConfigBuilder.CONFIG_FILENAME),
            "contextsPath": str(self.contextDirectory if builder is None else builder.contextDirectory()),
            "exists": not missing, "revision": None if builder is None else str(builder.revision),
            "writable": self._writable() if problem is None else False,
            "blockedReason": None if problem is None else "The Agent configuration is invalid",
            "values": None if builder is None else self._projection(builder), "redactedFields": [],
            "harness": None if impl is None else {"name": impl.name},
            "models": models, "contexts": contexts,
            "products": self.products(), "fieldNotes": dict(self.FIELD_NOTES),
        }
        if problem is not None:
            view["problem"] = problem
        return view

    def create(self, body: dict) -> dict:
        if not isinstance(body, dict) or set(body) - {"provider_config"}:
            raise ApiError(400, "Unsupported Agent configuration fields")
        business = self._business()
        impl = self._implementation(business)
        if impl is None:
            raise ApiError(422, "Select an OpenLibr harness first")
        try:
            sections = {"provider_config": body.get("provider_config", {})}
            builder = AgentConfigBuilder.createFrom(self.directory, sections, impl=impl, validateCandidate=lambda candidate: self.validateModel(candidate, impl, None if business is None else business.model))
        except AgentConfigConflict as error:
            raise ApiError(409, "Agent configuration already exists or is being changed by another writer") from None
        except AgentConfigRequestError as error:
            raise ApiError(400, MessageSanitizer.sanitize(error)) from None
        except (ValueError, TypeError, KeyError) as error:
            raise ApiError(422, "Agent provider configuration could not be created: " + MessageSanitizer.sanitize(error)) from None
        except OSError as error:
            raise ApiError(500, "Agent configuration could not be created") from None
        except Exception:
            raise ApiError(422, "Agent configuration could not be created") from None
        return self._view(builder, impl, published=True)

    def update(self, body: dict) -> dict:
        if not isinstance(body, dict) or set(body) - {"revision", "patch"}:
            raise ApiError(400, "Unsupported request fields")
        revision, patch = body.get("revision"), body.get("patch")
        if not isinstance(revision, str) or not revision.isascii() or not revision.isdecimal() or str(int(revision)) != revision:
            raise ApiError(400, "revision must be the revision returned by GET agent settings")
        if not isinstance(patch, dict) or set(patch) - {"provider_config"}:
            raise ApiError(400, "patch only supports provider_config")
        business = self._business()
        impl = self._implementation(business)
        if impl is None:
            raise ApiError(422, "Select an OpenLibr harness first")
        try:
            current = self.load(impl=impl)
        except ApiError as error:
            if error.status_code == 404:
                raise ApiError(409, "The Agent configuration does not exist") from None
            raise
        if current.revision != int(revision):
            raise ApiError(409, "The Agent configuration changed since it was read")
        translated = {"provider_config": {}}
        if "provider_config" in patch:
            replacement = patch["provider_config"]
            if not isinstance(replacement, dict) or any(value is None for value in replacement.values()):
                raise ApiError(422, "provider_config must contain complete provider entries")
            previous = current.provider_config.providers
            translated["provider_config"] = {**{name: None for name in previous if name not in replacement}, **replacement}
        try:
            builder = AgentConfigBuilder.updateFrom(self.directory, translated, expectedRevision=int(revision), impl=impl, validateCandidate=lambda candidate: self.validateModel(candidate, impl, None if business is None else business.model))
        except AgentConfigConflict as error:
            raise ApiError(409, "Agent configuration changed or is being changed by another writer") from None
        except AgentConfigRequestError as error:
            raise ApiError(400, MessageSanitizer.sanitize(error)) from None
        except (ValueError, TypeError, KeyError) as error:
            raise ApiError(422, "Agent configuration could not be saved: " + MessageSanitizer.sanitize(error)) from None
        except OSError as error:
            raise ApiError(500, "Agent configuration could not be saved") from None
        except Exception:
            raise ApiError(422, "Agent configuration could not be saved") from None
        return self._view(builder, impl, published=True)

    def models(self, *, refresh: bool = False) -> dict:
        business = self._business()
        impl = self._implementation(business)
        try:
            builder = self.load(impl=impl)
        except ApiError as error:
            if refresh or error.status_code >= 500:
                raise
            return self._modelsView(None, impl, reason=error.message)
        if refresh:
            if impl is None:
                raise ApiError(422, "Select an OpenLibr harness first")
            try:
                self.validateModel(builder, impl, None if business is None else business.model)
            except (ValueError, TypeError) as error:
                raise ApiError(422, "Invalid model configuration: " + MessageSanitizer.sanitize(error)) from None
            except Exception:
                raise ApiError(422, "Invalid model configuration") from None
            try:
                snapshot = ModelConfig.refresh(self.modelsFile, builder)
            except AgentConfigConflict as error:
                raise ApiError(409, "Model discovery source changed; refresh again") from None
            except ModelConfig.DiscoveryError:
                raise ApiError(502, "Model discovery failed") from None
            except ModelConfig.CloseError:
                raise ApiError(502, "Model discovery resource cleanup failed") from None
            except ModelConfig.PublicationError:
                raise ApiError(500, "Model cache publication failed") from None
            except OSError:
                raise ApiError(500, "Model discovery source could not be read") from None
            except Exception as error:
                raise ApiError(502, "Model discovery failed") from None
            return self._modelsView(builder, impl, snapshot=snapshot)
        return self._modelsView(builder, impl)

    def refreshModels(self) -> dict:
        return self.models(refresh=True)

    def _modelsView(self, builder, impl, *, snapshot=None, reason=None) -> dict:
        if builder is not None and impl is not None and snapshot is None:
            try:
                snapshot = ModelConfig.requireFresh(self.modelsFile, sourceRevision=builder.revision, harness=impl.name)
            except (FileNotFoundError, ValueError) as error:
                reason = "Model cache is missing, invalid or does not match the current configuration"
            except OSError as error:
                raise ApiError(500, "Model cache could not be read") from None
        if snapshot is None:
            return {"harness": None if impl is None else impl.name, "sourceRevision": None, "available": False, "stale": True, "discoveredAt": None, "models": [], "entries": [], "reason": (reason or "No matching model cache") + "; refresh or enter a model manually"}
        entries = [{"selector": impl.modelSelector(model), "label": impl.formatModel(model), "provider": model.provider, "name": model.name, "reasoning": model.reasoning, "contextWindow": None} for model in snapshot.specs]
        return {"harness": snapshot.harness, "sourceRevision": snapshot.sourceRevision, "available": True, "stale": False, "discoveredAt": snapshot.discoveredAt, "models": [entry["label"] for entry in entries], "entries": entries, "reason": "Historical discovery in the management environment; the actual runtime environment has not been verified."}

    def contexts(self) -> list[str]:
        try:
            return sorted(entry.stem for entry in self.contextDirectory.iterdir() if entry.is_file() and not entry.is_symlink() and entry.suffix == ".json")
        except FileNotFoundError:
            return []
        except OSError as error:
            raise ApiError(500, "Agent contexts could not be read") from None

    def products(self) -> list[dict]:
        return [{"name": name, "description": (impl.__doc__ or name).strip().splitlines()[0], "providerRequired": bool(impl.providerRequired), "providerId": impl.providerId} for name, impl in sorted(self._implementations.items())]

    @staticmethod
    def _projection(builder) -> dict:
        providers = {}
        for name, entry in builder.provider_config.providers.items():
            models = []
            for model in entry.models:
                item = {"name": model.name}
                for field in ("reasoning", "context_window", "max_tokens"):
                    value = getattr(model, field)
                    if value is not None:
                        item[field] = value
                models.append(item)
            providers[name] = {"gateway": entry.gateway, "api_key": entry.api_key, "models": models}
        return {"provider_config": providers, "revision": builder.revision}

    def _writable(self) -> bool:
        path = self.directory
        while not path.exists() and path != path.parent:
            path = path.parent
        return os.access(path, os.W_OK)
