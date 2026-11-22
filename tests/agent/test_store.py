"""Published configuration snapshots and their directory-scoped lifecycle."""

import json
import errno
import fcntl
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from openlibr.agent import (
    AgentConfigBuilder, AgentConfigConflict, Harness, ModelConfig, ModelSpec,
)

pytestmark = pytest.mark.integration


class StoreHarness(Harness):
    name = "store-test"

    def listModels(self):
        return [ModelSpec("vendor", "model")]

    def execute(self):
        pass


def entry(key="secret", model="model"):
    return {"gateway": "https://example.test/v1", "api_key": key,
            "models": [{"name": model}]}


def create(root, providers=None, **kwargs):
    return AgentConfigBuilder.createFrom(
        root, {"provider_config": providers if providers is not None else {"vendor": entry()}},
        impl=StoreHarness, **kwargs,
    )


def update(root, revision, providers, **kwargs):
    return AgentConfigBuilder.updateFrom(
        root, {"provider_config": providers}, expectedRevision=revision,
        impl=StoreHarness, **kwargs,
    )


def test_create_load_and_snapshot_projection_without_build(tmp_path, monkeypatch):
    created = create(tmp_path / "adapter")
    path = created.directory() / "config.json"
    assert created.revision == 0
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {
        "provider_config": {"vendor": entry()}, "revision": 0,
    }
    loaded = AgentConfigBuilder.loadFrom(path.parent)
    assert loaded.harness.impl() is None
    monkeypatch.setattr(AgentConfigBuilder, "build", lambda self: pytest.fail("built cfg"))
    path.unlink()
    assert loaded.revision == 0
    assert loaded.provider_config.require("vendor").api_key == "secret"
    assert loaded.directory() == path.parent
    assert loaded.contextDirectory() == path.parent / "contexts"
    assert stat.S_IMODE((path.parent / ".config.lock").stat().st_mode) == 0o600


def test_load_reads_provider_and_revision_from_one_document(tmp_path, monkeypatch):
    from pathlib import Path

    create(tmp_path)
    original = Path.read_bytes
    reads = []

    def read_once(path):
        reads.append(path)
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read_once)
    snapshot = AgentConfigBuilder.loadFrom(tmp_path, impl=StoreHarness)
    assert reads == [tmp_path / "config.json"]
    assert snapshot.revision == 0
    assert snapshot.provider_config.require("vendor").api_key == "secret"


def test_publication_uses_static_projection_for_product_hooks(tmp_path, monkeypatch):
    seen = []

    class ProjectionHarness(StoreHarness):
        @classmethod
        def _validateFixedConfig(cls, cfg):
            seen.append((cfg.harness.impl, cfg.harness.options, cfg.env.mode,
                         dict(cfg.env.env_vals), cfg.model(), cfg.provider_config.names()))
            with pytest.raises(TypeError):
                cfg.env.env_vals["X"] = "changed"

    monkeypatch.setattr(AgentConfigBuilder, "_compose", lambda self: pytest.fail("runtime cfg created"))
    created = AgentConfigBuilder.createFrom(
        tmp_path, {"provider_config": {"vendor": entry()}}, impl=ProjectionHarness,
    )
    AgentConfigBuilder.updateFrom(tmp_path, {"provider_config": {"vendor": entry("next")}},
                                  expectedRevision=created.revision, impl=ProjectionHarness)
    assert len(seen) == 2
    assert all(item[0] is ProjectionHarness and item[2:] == ("host", {}, None, ("vendor",)) for item in seen)
    assert AgentConfigBuilder.loadFrom(tmp_path).provider_config.require("vendor").api_key == "next"


def test_build_validates_the_returned_config(tmp_path):
    seen = []

    class CapturingHarness(StoreHarness):
        @classmethod
        def _validateFixedConfig(cls, cfg):
            seen.append(cfg)

    builder = AgentConfigBuilder().harness(CapturingHarness)
    cfg = builder.build()
    assert seen == [cfg] and seen[0] is cfg
    assert cfg.env.requested_workspace is None
    assert not cfg.env.owns_workspace


@pytest.mark.parametrize("invalid,field", [
    ({"api_key": "secret"}, "gateway"),
    ({"gateway": "https://example.test"}, "api_key"),
    ({"gateway": "https://example.test", "api_key": "x", "extra": 1}, "extra"),
    ({"gateway": "https://example.test", "api_key": "x", "models": {}}, "models"),
    ({"gateway": "https://example.test", "api_key": "x", "models": [{"name": "m"}, {"name": "m"}]}, "duplicate"),
])
def test_invalid_provider_shapes_do_not_publish(tmp_path, invalid, field):
    with pytest.raises(ValueError, match=f"(?i){field}"):
        create(tmp_path, {"vendor": invalid})
    assert not (tmp_path / "config.json").exists()


def test_full_provider_values_round_trip_without_environment(tmp_path):
    model = {"name": "m", "reasoning": "high", "context_window": 4096, "max_tokens": 100}
    published = create(tmp_path, {"vendor": {**entry(), "models": [model]}})
    published.env.env_vals.set("TOKEN", "transient")
    saved = published.saveTo()
    assert json.loads((tmp_path / "config.json").read_text()) == {
        "provider_config": {"vendor": {**entry(), "models": [model]}}, "revision": 1,
    }
    assert AgentConfigBuilder.loadFrom(tmp_path).provider_config == saved.provider_config


def test_patch_replaces_and_deletes_only_named_providers(tmp_path):
    created = create(tmp_path, {"a": entry("a"), "b": entry("b"), "c": entry("c")})
    seen = []

    def inspect(candidate):
        seen.append((candidate.revision, candidate.provider_config))

    changed = update(tmp_path, created.revision, {"a": entry("new"), "b": None},
                     validateCandidate=inspect)
    assert seen[0][0] == 0
    assert set(seen[0][1].providers) == {"a", "c"}
    assert seen[0][1].require("a").api_key == "new"
    assert changed.revision == 1
    assert changed.provider_config == seen[0][1]
    assert created.provider_config.require("b").api_key == "b"
    with pytest.raises(ValueError):
        update(tmp_path, 1, {"missing": None})
    with pytest.raises(ValueError, match="gateway"):
        update(tmp_path, 1, {"a": {"api_key": "partial"}})
    assert AgentConfigBuilder.loadFrom(tmp_path).revision == 1


def test_callback_cannot_mutate_published_candidate(tmp_path):
    created = create(tmp_path)
    before = (tmp_path / "config.json").read_bytes()

    def mutate(candidate):
        candidate.harness.impl(None)

    with pytest.raises(ValueError, match="must not modify"):
        update(tmp_path, created.revision, {"vendor": entry("new")},
               validateCandidate=mutate)
    assert (tmp_path / "config.json").read_bytes() == before


def test_callback_exception_does_not_publish(tmp_path):
    created = create(tmp_path)
    before = (tmp_path / "config.json").read_bytes()

    def reject(candidate):
        raise ValueError("rejected")

    with pytest.raises(ValueError, match="rejected"):
        update(tmp_path, created.revision, {"vendor": entry("new")},
               validateCandidate=reject)
    assert (tmp_path / "config.json").read_bytes() == before


def test_save_unconditional_overwrite_increments_and_returns_new_snapshot(tmp_path):
    first = create(tmp_path)
    second = first.saveTo()
    third = first.saveTo(expectedRevision=None)
    assert (first.revision, second.revision, third.revision) == (0, 1, 2)
    assert AgentConfigBuilder.loadFrom(tmp_path).revision == 2
    with pytest.raises(AgentConfigConflict):
        first.saveTo(expectedRevision=0)
    assert AgentConfigBuilder.loadFrom(tmp_path).revision == 2


def test_explicit_copy_and_distinct_directories_do_not_share_identity(tmp_path):
    first = create(tmp_path / "first")
    second = create(tmp_path / "second", {"other": entry("other")})
    derived = AgentConfigBuilder(first)
    assert derived.revision is None
    assert derived.directory() == first.directory()
    copied = derived.saveTo(tmp_path / "copy")
    assert copied.revision == 0
    assert copied.directory() == tmp_path / "copy"
    assert derived.directory() == first.directory()
    assert second.provider_config.require("other").api_key == "other"
    assert AgentConfigBuilder.loadFrom(first.directory()).provider_config == copied.provider_config


def test_independent_builder_does_not_read_default_config(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    directory = tmp_path / ".agents" / "adapter"
    create(directory)
    fresh = AgentConfigBuilder().harness(StoreHarness)
    assert fresh.revision is None
    assert not fresh.provider_config.providers
    assert fresh.directory() == directory
    assert not fresh.build().provider_config.providers


def test_parallel_writers_allocate_distinct_revisions(tmp_path):
    initial = create(tmp_path)
    barrier = threading.Barrier(4)

    def write(_):
        builder = AgentConfigBuilder(initial)
        barrier.wait(timeout=5)
        for _ in range(1000):
            try:
                return builder.saveTo().revision
            except AgentConfigConflict:
                time.sleep(0.001)
        pytest.fail("writers could not publish after retries")

    with ThreadPoolExecutor(max_workers=4) as pool:
        revisions = list(pool.map(write, range(4)))
    assert sorted(revisions) == [1, 2, 3, 4]
    assert AgentConfigBuilder.loadFrom(tmp_path).revision == 4


def test_locked_publication_entries_conflict_and_can_retry(tmp_path):
    initial = create(tmp_path)
    before = (tmp_path / "config.json").read_bytes()
    with (tmp_path / ".config.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for publish in (
            lambda: create(tmp_path),
            lambda: update(tmp_path, initial.revision, {"vendor": entry("new")}),
            lambda: initial.saveTo(),
        ):
            with pytest.raises(AgentConfigConflict, match="another writer"):
                publish()
        assert (tmp_path / "config.json").read_bytes() == before

    updated = update(tmp_path, initial.revision, {"vendor": entry("new")})
    assert updated.revision == 1
    assert updated.provider_config.require("vendor").api_key == "new"


def test_publication_lock_propagates_io_errors(tmp_path, monkeypatch):
    initial = create(tmp_path)
    before = (tmp_path / "config.json").read_bytes()

    def fail(*args):
        raise OSError(errno.EIO, "lock I/O failure")

    monkeypatch.setattr(fcntl, "flock", fail)
    with pytest.raises(OSError, match="lock I/O failure"):
        initial.saveTo()
    assert (tmp_path / "config.json").read_bytes() == before


def test_stale_update_and_duplicate_create_preserve_published_file(tmp_path):
    initial = create(tmp_path)
    update(tmp_path, initial.revision, {"vendor": entry("updated")})
    before = (tmp_path / "config.json").read_bytes()
    with pytest.raises(AgentConfigConflict):
        update(tmp_path, initial.revision, {"vendor": entry("stale")})
    with pytest.raises(AgentConfigConflict):
        create(tmp_path)
    assert (tmp_path / "config.json").read_bytes() == before


def test_unpublished_builder_cannot_refresh_models(tmp_path):
    published = create(tmp_path)
    unpublished = AgentConfigBuilder(published)
    with pytest.raises(ValueError):
        ModelConfig.refresh(tmp_path / "models.json", unpublished)
    assert not (tmp_path / "models.json").exists()


def test_configuration_publish_invalidates_cache_and_failure_does_not(tmp_path):
    first = create(tmp_path)
    path = tmp_path / "models.json"
    cache = ModelConfig((ModelSpec("vendor", "model"),), "now", False,
                        StoreHarness.name, first.revision)
    cache.save(path)
    with pytest.raises(AgentConfigConflict):
        update(tmp_path, first.revision + 1, {"vendor": entry("bad")})
    assert ModelConfig.load(path) == cache
    updated = update(tmp_path, first.revision, {"vendor": entry("new")})
    with pytest.raises(ValueError):
        ModelConfig.requireFresh(path, sourceRevision=updated.revision,
                                 harness=StoreHarness.name)


def test_atomic_config_replace_failure_preserves_config_and_cache(tmp_path, monkeypatch):
    from openlibr.agent.utils import configbuilder

    published = create(tmp_path)
    cache = ModelConfig((ModelSpec("vendor", "model"),), "now", False,
                        StoreHarness.name, published.revision)
    cache.save(tmp_path / "models.json")
    before = (tmp_path / "config.json").read_bytes()

    def fail(source, target):
        raise OSError("replace failed")

    monkeypatch.setattr(configbuilder.os, "replace", fail)
    with pytest.raises(OSError, match="replace failed"):
        update(tmp_path, published.revision, {"vendor": entry("new")})
    assert (tmp_path / "config.json").read_bytes() == before
    assert ModelConfig.load(tmp_path / "models.json") == cache
    assert not list(tmp_path.glob(".config-*"))


def test_actual_refresh_publishes_models_and_closes_harness(tmp_path):
    closed = []

    class DiscoveryHarness(StoreHarness):
        def close(self):
            closed.append(True)
            super().close()

    published = AgentConfigBuilder.createFrom(
        tmp_path, {"provider_config": {"vendor": entry()}}, impl=DiscoveryHarness,
    )
    path = tmp_path / "models.json"
    cache = ModelConfig.refresh(path, published)
    assert closed == [True]
    assert cache.specs == (ModelSpec("vendor", "model"),)
    assert ModelConfig.requireFresh(path, sourceRevision=0, harness=DiscoveryHarness.name) == cache
    assert "secret" not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_refresh_failure_closes_harness_and_preserves_cache(tmp_path):
    closed = []

    class FailingHarness(StoreHarness):
        def listModels(self):
            raise RuntimeError("discovery failed")

        def close(self):
            closed.append(True)
            super().close()

    published = AgentConfigBuilder.createFrom(
        tmp_path, {"provider_config": {"vendor": entry()}}, impl=FailingHarness,
    )
    path = tmp_path / "models.json"
    cache = ModelConfig((ModelSpec("vendor", "model"),), "now", False,
                        FailingHarness.name, published.revision)
    cache.save(path)
    with pytest.raises(RuntimeError, match="discovery failed"):
        ModelConfig.refresh(path, published)
    assert closed == [True]
    assert ModelConfig.load(path) == cache


def test_cache_invalidation_failure_does_not_undo_publication(tmp_path, monkeypatch):
    published = create(tmp_path)

    def fail(*args, **kwargs):
        raise OSError("cache unavailable")

    monkeypatch.setattr(ModelConfig, "invalidate", fail)
    updated = update(tmp_path, published.revision, {"vendor": entry("new")})
    assert updated.revision == 1
    assert AgentConfigBuilder.loadFrom(tmp_path).provider_config.require("vendor").api_key == "new"


def test_cache_errors_and_corrupt_invalidation(tmp_path):
    path = tmp_path / "models.json"
    with pytest.raises(FileNotFoundError):
        ModelConfig.requireFresh(path, sourceRevision=0, harness=StoreHarness.name)
    with pytest.raises(ValueError, match="timestamp"):
        ModelConfig((ModelSpec("vendor", "model"),)).save(path)
    path.write_text("{bad json")
    with pytest.raises(ValueError, match="invalid"):
        ModelConfig.load(path)
    repaired = ModelConfig.invalidate(path, harness=StoreHarness.name)
    assert repaired.stale and repaired.specs == ()
    with pytest.raises(ValueError, match="stale"):
        ModelConfig.requireFresh(path, sourceRevision=0, harness=StoreHarness.name)
