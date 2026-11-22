import json
import threading
from pathlib import Path

import pytest

from openlibr.agent.utils.config import ModelConfig, ModelSpec, ProviderConfig, ProviderEntry
from openlibr.agent.utils.configbuilder import AgentConfigBuilder

pytestmark = pytest.mark.integration


def test_load_distinguishes_missing_malformed_and_io(tmp_path, monkeypatch):
    path = tmp_path / "models.json"
    assert ModelConfig.load(path) is None
    path.write_text("{invalid")
    with pytest.raises(ValueError):
        ModelConfig.load(path)
    path.unlink()
    path.mkdir()
    with pytest.raises(IsADirectoryError):
        ModelConfig.load(path)
    def unreadable(self, *args, **kwargs):
        raise PermissionError("private path")
    monkeypatch.setattr(Path, "read_text", unreadable)
    with pytest.raises(PermissionError):
        ModelConfig.load(path)


def test_cache_requires_both_sources_and_rejects_legacy(tmp_path):
    path = tmp_path / "models.json"
    cache = ModelConfig((ModelSpec("p", "m"),), "now", False, "product", 3)
    cache.save(path)
    assert ModelConfig.requireFresh(path, sourceRevision=3, harness="product") == cache
    for revision, harness in ((4, "product"), (3, "other")):
        with pytest.raises(ValueError):
            ModelConfig.requireFresh(path, sourceRevision=revision, harness=harness)
    document = cache.toDocument()
    del document["sourceRevision"]
    path.write_text(json.dumps(document))
    assert ModelConfig.load(path).sourceRevision is None
    with pytest.raises(ValueError):
        ModelConfig.requireFresh(path, sourceRevision=3, harness="product")
    assert ModelConfig.invalidate(path).stale


def test_refresh_late_result_keeps_old_source_and_releases_resources(tmp_path, monkeypatch):
    entered = threading.Event()
    proceed = threading.Event()
    released = []

    class Config:
        def _releaseResources(self):
            released.append("config")

    class Harness:
        name = "product"

        def __init__(self, cfg):
            self.cfg = cfg

        def listModels(self):
            entered.set()
            assert proceed.wait(5)
            return (ModelSpec("p", "m"),)

        def close(self):
            released.append("harness")

    builder = AgentConfigBuilder()
    builder._adapter_home = tmp_path
    builder._revision = 1
    builder.harness(Harness)
    current = {"revision": 1, "provider": builder.provider_config}

    def load(cls, root, *, impl):
        snapshot = AgentConfigBuilder(builder)
        snapshot._revision = current["revision"]
        snapshot._provider_config = current["provider"]
        return snapshot

    monkeypatch.setattr(AgentConfigBuilder, "loadFrom", classmethod(load), raising=False)
    monkeypatch.setattr(AgentConfigBuilder, "build", lambda self: Config())
    failures = []

    def refresh():
        try:
            ModelConfig.refresh(tmp_path / "models.json", builder)
        except Exception as error:
            failures.append(error)

    thread = threading.Thread(target=refresh)
    thread.start()
    assert entered.wait(5)
    current["revision"] = 2
    current["provider"] = ProviderConfig({"p": ProviderEntry("https://example.com", "secret")})
    proceed.set()
    thread.join(5)
    assert not thread.is_alive()
    assert len(failures) == 1 and isinstance(failures[0], ValueError)
    assert released == ["harness", "config"]
    path = tmp_path / "models.json"
    assert ModelConfig.load(path).sourceRevision == 1
    with pytest.raises(ValueError):
        ModelConfig.requireFresh(path, sourceRevision=2, harness="product")
    assert "secret" not in path.read_text()
