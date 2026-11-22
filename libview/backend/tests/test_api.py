from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient
import pytest

from openlibr.config import Config
from openlibr.storage.library import KnowledgeLibrary

from libview.app import create_app
from libview.library import GitMetadata
from .conftest import (
    buildContents, fileHashes, initLibraryGit, makeCheckpoint, writeConfig,
    writeLibrary,
)


pytestmark = pytest.mark.integration


def test_missing_config_is_read_only_and_returns_empty_overview(tmp_path):
    missing = tmp_path / "missing" / "config.json"
    app = create_app(missing)
    response = TestClient(app).get("/api/overview")
    assert response.status_code == 200
    payload = response.json()
    assert not missing.exists()
    assert not missing.parent.exists()
    assert payload["snapshotId"] is None
    assert payload["counts"] is None
    assert payload["changes"] is None
    assert payload["run"] is None
    assert payload["source"]["config"] == str(missing.resolve())
    assert payload["source"]["state"] is None
    assert payload["issues"] == []
    assert payload["configuration"] == "missing"
    assert payload["consistent"] is True
    assert payload["git"]["error"] is None
    assert payload["liveness"]["status"] == "unknown"
    network = TestClient(app).get("/api/network").json()
    assert network["status"] == "idle"
    assert network["issues"] == []
    assert network["processes"] == network["connections"] == []
    assert not missing.parent.exists()


def test_empty_config_directory_and_later_initialization_are_normal(tmp_path):
    configDir = tmp_path / "openlibr"
    configDir.mkdir()
    client = TestClient(create_app(configDir / "config.json"))
    assert client.get("/api/overview").json()["configuration"] == "missing"
    assert list(configDir.iterdir()) == []
    config = writeConfig(configDir, configDir / "library")
    payload = client.get("/api/overview").json()
    assert payload["configuration"] == "ready"
    assert payload["issues"] == []
    assert payload["counts"] == {"facts": 0, "derived": 0, "tags": 0}
    assert payload["run"] is None
    assert payload["git"]["error"] is None
    assert not config.getPath("library").exists()
    assert not config.getPath("logs").exists()
    assert not config.getPath("state").exists()


def test_invalid_config_is_not_silenced_as_missing(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{invalid JSON", encoding="utf-8")
    payload = TestClient(create_app(path)).get("/api/overview").json()
    assert payload["configuration"] == "invalid"
    assert payload["issues"] and "Invalid OpenLibr configuration" in payload["issues"][0]
    assert path.read_text(encoding="utf-8") == "{invalid JSON"


def test_overview_and_detail_follow_shared_contract(tmp_path):
    library = tmp_path / "library"
    before, after, tagId, expIds = buildContents()
    expIds = expIds.split(",")
    writeLibrary(library, before)
    config = writeConfig(tmp_path, library)
    checkpoint = makeCheckpoint(tmp_path, config, after, before)
    assert checkpoint["pending"] is None
    app = create_app(config.configFile)
    client = TestClient(app)

    overview = client.get("/api/overview")
    assert overview.status_code == 200
    payload = overview.json()
    assert set(payload) == {
        "observedAt", "snapshotId", "source", "issues", "consistent",
        "liveness", "run", "stages", "events", "counts", "changes", "git", "configuration",
    }
    assert payload["snapshotId"]
    assert payload["source"]["config"] == str(config.configFile)
    assert payload["source"]["state"] == str(config.getPath("state"))
    assert payload["source"]["library"] == str(library.resolve())
    assert payload["consistent"] is True
    assert payload["counts"] == {"facts": 1, "derived": 1, "tags": 1}
    assert payload["changes"] == {"added": 0, "updated": 1, "deleted": 0}
    assert any("differ" in issue for issue in payload["issues"])
    assert payload["run"]["operation"] == "add"
    assert payload["run"]["checkpointPresent"] is True
    assert payload["run"]["historical"] is False
    assert len(payload["stages"]) == 5
    assert payload["stages"][1]["status"] == "stopped"
    assert payload["stages"][0]["status"] == "pending"
    assert payload["events"][0]["event"] in {"state_changed", "run_finished"}
    snapshotId = payload["snapshotId"]

    graph = client.get("/api/graph", params={"snapshot": snapshotId})
    assert graph.status_code == 200
    graphPayload = graph.json()
    assert set(graphPayload) == {
        "snapshotId", "nodes", "links", "memberships", "total", "truncated",
    }
    assert graphPayload["total"] == 3
    assert all(set(node) == {"id", "kind", "title"} for node in graphPayload["nodes"])
    assert all(set(link) == {"source", "target", "relation", "reason"} for link in graphPayload["links"])
    assert {link["relation"] for link in graphPayload["links"]} == {"Primary", "Related"}
    assert all(
        set(membership) == {"experience", "associations"}
        and set(membership["experience"]) == {"id", "kind", "title"}
        and all(
            set(association) == {"tag", "relation", "reason"}
            and set(association["tag"]) == {"id", "kind", "title"}
            for association in membership["associations"]
        )
        for membership in graphPayload["memberships"]
    )
    assert {membership["experience"]["id"] for membership in graphPayload["memberships"]} == set(expIds)
    assert {
        association["relation"]
        for membership in graphPayload["memberships"]
        for association in membership["associations"]
    } == {"Primary", "Related"}
    focused = client.get("/api/graph", params={"snapshot": snapshotId, "focus": tagId}).json()
    assert focused["total"] == 3
    assert {node["id"] for node in focused["nodes"]} == {tagId, *expIds}
    assert focused["nodes"][0]["id"] == tagId

    resource = client.get(f"/api/resources/{tagId}", params={"snapshot": snapshotId})
    assert resource.status_code == 200
    assert resource.json()["resource"]["title"] == "beta"
    assert resource.json()["resource"]["fields"]["name"] == "beta"
    experience = client.get(f"/api/resources/{expIds[0]}", params={"snapshot": snapshotId}).json()
    assert experience["resource"]["kind"] == "fact"
    assert {"title", "cue", "conclusion", "tagAsso", "environment", "background", "process", "results"} <= set(experience["resource"]["fields"])

    changes = client.get(
        "/api/changes", params={"snapshot": snapshotId, "basis": "iteration"},
    )
    assert changes.status_code == 200
    changesPayload = changes.json()
    assert changesPayload["available"] is True
    assert changesPayload["counts"] == {"added": 0, "updated": 1, "deleted": 0}
    assert changesPayload["items"][0]["kind"] == "tag"
    assert changesPayload["items"][0]["fields"] == ["name"]
    assert changesPayload["items"][0]["before"]["title"] == "alpha"
    assert changesPayload["items"][0]["after"]["title"] == "beta"
    working = client.get(
        "/api/changes", params={"snapshot": snapshotId, "basis": "working"},
    ).json()
    assert working["available"] is False

    runs = client.get("/api/runs")
    assert runs.status_code == 200
    runsPayload = runs.json()
    assert runsPayload["total"] == 1
    runId = runsPayload["items"][0]["runId"]
    detail = client.get(f"/api/runs/{runId}")
    assert detail.status_code == 200
    detailPayload = detail.json()
    assert set(detailPayload) == {"run", "stages", "events", "issues"}
    assert detailPayload["run"]["runId"] == runId
    assert 1 <= len(detailPayload["events"]) <= 200
    assert all(set(event) == {
        "timestamp", "event", "trigger", "activity", "action",
        "itemId", "invocationId", "level", "message",
    } for event in detailPayload["events"])

    history = client.get("/api/history").json()
    assert history == {"items": [], "total": 0, "offset": 0, "limit": 30, "head": None}
    network = client.get("/api/network").json()
    assert set(network) == {
        "observedAt", "status", "label", "liveness", "processes",
        "connections", "interfaces", "issues", "note",
    }
    assert network["status"] == "idle"
    assert network["connections"] == []

    assert client.get("/api/resources/missing", params={"snapshot": snapshotId}).status_code == 404
    assert client.get("/api/graph", params={"snapshot": "snap-missing"}).status_code == 409
    assert client.get("/api/commits/nothex").status_code == 400
    assert client.get("/api/changes", params={"snapshot": snapshotId, "basis": "bogus"}).status_code == 400
    assert client.get("/api/changes", params={"snapshot": snapshotId, "kind": "bogus"}).status_code == 400


def test_state_digest_error_is_reported_without_using_checkpoint(tmp_path):
    library = tmp_path / "library"
    before, after, _, _ = buildContents()
    writeLibrary(library, after)
    config = writeConfig(tmp_path, library)
    makeCheckpoint(tmp_path, config, after, before)
    statePath = config.getPath("state")
    state = json.loads(statePath.read_text(encoding="utf-8"))
    state["checkpointDigest"] = "0" * 64
    statePath.write_text(json.dumps(state), encoding="utf-8")

    response = TestClient(create_app(config.configFile)).get("/api/overview")
    assert response.status_code == 200
    payload = response.json()
    assert any("digest" in issue.lower() for issue in payload["issues"])
    assert payload["run"]["historical"] is True
    assert payload["run"]["operation"] is None
    assert payload["run"]["checkpointPresent"] is False
    assert payload["liveness"]["status"] == "stopped"
    assert payload["snapshotId"]


def test_snapshot_cache_is_bounded_and_detail_is_consistent(tmp_path):
    library = tmp_path / "library"
    seed = KnowledgeLibrary(tmp_path / "seed")
    tag = seed.graph.createTag("name0")
    writeLibrary(library, seed.serialize())
    config = writeConfig(tmp_path, library)
    client = TestClient(create_app(config.configFile))

    first = client.get("/api/overview").json()["snapshotId"]
    retainedId = None
    for index in range(1, 18):
        seed.graph.renameTag(tag.id, f"name{index}")
        writeLibrary(library, seed.serialize())
        time.sleep(0.002)
        response = client.get("/api/overview")
        assert response.status_code == 200
        snapshotId = response.json()["snapshotId"]
        if index == 2:
            retainedId = snapshotId
    assert first
    assert retainedId
    assert client.get(f"/api/resources/{tag.id}", params={"snapshot": first}).status_code == 409
    retained = client.get(f"/api/resources/{tag.id}", params={"snapshot": retainedId})
    assert retained.status_code == 200
    assert retained.json()["resource"]["title"] == "name2"
    current = client.get(f"/api/resources/{tag.id}", params={"snapshot": client.get("/api/overview").json()["snapshotId"]}).json()
    assert current["resource"]["title"] == "name17"


def test_invalid_jsonl_surfaces_as_local_issue(tmp_path):
    library = tmp_path / "library"
    _, after, _, _ = buildContents()
    broken = dict(after)
    broken["fact.jsonl"] = "{broken}\n"
    writeLibrary(library, broken)
    config = writeConfig(tmp_path, library)
    response = TestClient(create_app(config.configFile)).get("/api/overview")
    assert response.status_code == 200
    payload = response.json()
    assert payload["snapshotId"] is None
    assert payload["counts"] is None
    assert payload["consistent"] is False
    assert any("Invalid" in issue for issue in payload["issues"])


def test_api_calls_do_not_modify_config_state_logs_or_library(tmp_path):
    library = tmp_path / "library"
    before, after, _, _ = buildContents()
    writeLibrary(library, after)
    initLibraryGit(library)
    config = writeConfig(tmp_path, library)
    makeCheckpoint(tmp_path, config, after, before)
    beforeHashes = fileHashes(tmp_path)
    app = create_app(config.configFile)
    client = TestClient(app)
    overview = client.get("/api/overview").json()
    client.get("/api/runs")
    client.get("/api/network")
    snapshotId = overview["snapshotId"]
    if snapshotId:
        client.get("/api/graph", params={"snapshot": snapshotId})
        client.get("/api/changes", params={"snapshot": snapshotId})
        client.get("/api/changes", params={"snapshot": snapshotId, "basis": "working"})
    history = client.get("/api/history").json()
    if history["items"]:
        client.get(f"/api/commits/{history['items'][0]['shortHash']}")
    afterHashes = fileHashes(tmp_path)
    assert afterHashes == beforeHashes


def test_api_prefix_and_static_files_do_not_collide(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>libview</title>\n", encoding="utf-8")
    (dist / "assets").mkdir()
    (dist / "assets/index-abc123.js").write_text("console.log(1)\n", encoding="utf-8")
    app = create_app(tmp_path / "missing.json", frontend_dist=dist)
    client = TestClient(app)
    assert client.get("/api/not-a-route").status_code == 404
    assert client.get("/api/not-a-route").headers["content-type"].startswith("application/json")
    root = client.get("/")
    assert root.status_code == 200
    assert "libview" in root.text
    assert root.headers["cache-control"] == "no-store"
    fallback = client.get("/knowledge")
    assert fallback.status_code == 200
    assert fallback.headers["cache-control"] == "no-store"
    asset = client.get("/assets/index-abc123.js")
    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    missingAsset = client.get("/missing.js")
    assert missingAsset.status_code == 404


def test_layout_write_requires_same_origin(tmp_path):
    client = TestClient(create_app(tmp_path / "missing.json", frontend_dist=tmp_path))
    payload = {"tags": [{"id": "tag-a", "title": "A"}], "groups": []}
    same = client.post(
        "/api/layout",
        json=payload,
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
    )
    assert same.status_code == 200, same.text
    cross = client.post(
        "/api/layout",
        json=payload,
        headers={"Origin": "http://evil.example"},
    )
    assert cross.status_code == 403
    fetch = client.post(
        "/api/layout",
        json=payload,
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert fetch.status_code == 403


def test_layout_endpoint_returns_deterministic_positions(tmp_path):
    app = create_app(tmp_path / "missing.json", frontend_dist=tmp_path)
    client = TestClient(app)
    payload = {
        "tags": [
            {"id": "tag-a", "title": "A"},
            {"id": "tag-b", "title": "B"},
        ],
        "groups": [
            {"tagIds": ["tag-a", "tag-b"], "count": 1},
        ],
    }
    first = client.post("/api/layout", json=payload)
    second = client.post("/api/layout", json=payload)
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()
    positions = dict(first.json()["positions"])
    assert set(positions) == {"tag-a", "tag-b", "hyperedge:5:tag-a5:tag-b"}
    for point in positions.values():
        assert isinstance(point["x"], (int, float))
        assert isinstance(point["y"], (int, float))

    invalid = client.post("/api/layout", json={"tags": "bad", "groups": []})
    assert invalid.status_code == 400


@pytest.mark.parametrize(
    "payload",
    [
        {
            "tags": [
                {"id": "tag-a", "title": "A"},
                {"id": "tag-a", "title": "B"},
            ],
            "groups": [],
        },
        {
            "tags": [{"id": "tag-a", "title": "A"}],
            "groups": [{"tagIds": [], "count": 1}],
        },
        {
            "tags": [
                {"id": "tag-a", "title": "A"},
                {"id": "tag-b", "title": "B"},
            ],
            "groups": [{"tagIds": ["tag-a", "tag-a"], "count": 1}],
        },
        {
            "tags": [{"id": "tag-a", "title": "A"}],
            "groups": [{"tagIds": ["tag-a"], "count": 0}],
        },
        {
            "tags": [{"id": "tag-a", "title": "A"}],
            "groups": [{"tagIds": ["tag-a"], "count": -1}],
        },
        {
            "tags": [{"id": "tag-a", "title": "A"}],
            "groups": [{"tagIds": ["tag-a"], "count": 1.5}],
        },
        {
            "tags": [{"id": "tag-a", "title": "A"}],
            "groups": [{"tagIds": ["tag-a"], "count": True}],
        },
        {
            "tags": [{"id": "tag-a", "title": "A"}],
            "groups": [{"tagIds": ["tag-missing"], "count": 1}],
        },
    ],
)
def test_layout_endpoint_rejects_invalid_groups(tmp_path, payload):
    client = TestClient(create_app(tmp_path / "missing.json", frontend_dist=tmp_path))
    assert client.post("/api/layout", json=payload).status_code == 400


def test_layout_endpoint_rejects_excessive_group_size_without_expanding(tmp_path):
    client = TestClient(create_app(tmp_path / "missing.json", frontend_dist=tmp_path))
    tags = [{"id": "tag-a", "title": "A"}]
    tooMany = client.post(
        "/api/layout",
        json={"tags": tags, "groups": [{"tagIds": ["tag-a"], "count": 1_000_001}]},
    )
    assert tooMany.status_code == 413


def test_history_snapshot_is_not_used_as_live_fallback(tmp_path):
    library = tmp_path / "library"
    _, after, _, _ = buildContents()
    writeLibrary(library, after)
    initLibraryGit(library)
    config = writeConfig(tmp_path, library)
    app = create_app(config.configFile)
    monitor = app.state.monitor
    head = GitMetadata(library).head()
    historical = monitor.readGraph(None, head, None, 0, 100)
    assert historical["snapshotId"]
    monitor._buildSnapshot = lambda binding, state: (None, ["forced inconsistency"], False)
    payload = monitor.observe()
    assert payload["snapshotId"] is None
    assert payload["counts"] is None


def test_live_fallback_does_not_cross_library_after_config_change(tmp_path):
    libraryA = tmp_path / "libraryA"
    _, after, _, _ = buildContents()
    writeLibrary(libraryA, after)
    config = writeConfig(tmp_path, libraryA)
    monitor = create_app(config.configFile).state.monitor
    first = monitor.observe()
    assert first["snapshotId"]

    libraryB = tmp_path / "libraryB"
    seed = KnowledgeLibrary(tmp_path / "seedB")
    seed.graph.createTag("gamma")
    writeLibrary(libraryB, seed.serialize())
    writeConfig(tmp_path, libraryB)
    monitor._buildSnapshot = lambda binding, state: (None, ["forced inconsistency"], False)
    payload = monitor.observe()
    assert payload["snapshotId"] is None
    assert payload["counts"] is None
    assert payload["source"]["library"] == str(libraryB.resolve())


@pytest.mark.parametrize("mode", ["root", "schema"])
def test_checkpoint_scope_mismatch_is_not_used_as_current_graph(tmp_path, mode):
    libraryA = tmp_path / "libraryA"
    before, after, _, _ = buildContents()
    writeLibrary(libraryA, after)

    libraryB = tmp_path / "libraryB"
    seed = KnowledgeLibrary(tmp_path / "seedB")
    seed.graph.createTag("gamma")
    writeLibrary(libraryB, seed.serialize())
    config = writeConfig(tmp_path, libraryB)
    if mode == "root":
        root = str(libraryA.resolve())
        schema = 1
    else:
        root = str(libraryB.resolve())
        schema = 2
    makeCheckpoint(
        tmp_path, config, after, before,
        libraryRoot=root, schemaVersion=schema,
    )
    client = TestClient(create_app(config.configFile))
    payload = client.get("/api/overview").json()
    assert any(
        "library root" in issue or "schemaVersion" in issue
        for issue in payload["issues"]
    )
    assert payload["snapshotId"]
    assert payload["counts"] == {"facts": 0, "derived": 0, "tags": 1}
    graph = client.get("/api/graph", params={"snapshot": payload["snapshotId"]}).json()
    assert [node["title"] for node in graph["nodes"]] == ["gamma"]


def test_graph_pages_accumulate_all_nodes_and_edges_without_loss(tmp_path):
    seed = KnowledgeLibrary(tmp_path / "seedGraph")
    tags = [seed.graph.createTag(f"tag{index}") for index in range(3)]
    builder = seed.graph.createExperienceBuilder()
    for index in range(7):
        builder.createDerived(
            None,
            {
                "title": f"derived {index}",
                "cue": "cue",
                "conclusion": "conclusion",
                "desc": "description",
                "tagAsso": [
                    {
                        "tag": tag.name,
                        "relation": "Primary",
                        "reason": f"reason {index} {tag.name}",
                    }
                    for tag in tags
                ],
            },
        )
    contents = seed.serialize()
    library = tmp_path / "library"
    writeLibrary(library, contents)
    config = writeConfig(tmp_path, library)
    client = TestClient(create_app(config.configFile))
    snapshotId = client.get("/api/overview").json()["snapshotId"]

    graph = KnowledgeLibrary.parseContents(contents)
    expectedNodes = {tag.id for tag in graph.getAllTags()} | {
        experience.id for experience in graph.getExperiences()
    }
    expectedEdges = {
        (experience.id, association.tag.id, association.relation.value, association.reason)
        for experience in graph.getExperiences()
        for association in experience.tagAssociations
    }
    expectedMemberships = {
        experience.id: {
            (association.tag.id, association.relation.value, association.reason)
            for association in experience.tagAssociations
        }
        for experience in graph.getExperiences()
    }
    total = len(expectedNodes)
    assert total == 10

    accumulatedNodes = []
    accumulatedLinks = []
    accumulatedMemberships = {}
    seenNodes = set()
    offset = 0
    while offset < total:
        payload = client.get(
            "/api/graph",
            params={"snapshot": snapshotId, "offset": offset, "limit": 2},
        ).json()
        assert payload["snapshotId"] == snapshotId
        assert payload["total"] == total
        assert len(payload["nodes"]) <= 2
        assert payload["truncated"] is (offset + len(payload["nodes"]) < total)
        pageIds = [node["id"] for node in payload["nodes"]]
        assert len(pageIds) == len(set(pageIds))
        for nodeId in pageIds:
            assert nodeId not in seenNodes
            seenNodes.add(nodeId)
            accumulatedNodes.append(nodeId)
        pageLinks = []
        for link in payload["links"]:
            key = (link["source"], link["target"], link["relation"], link["reason"])
            assert link["source"] in pageIds or link["target"] in pageIds
            pageLinks.append(key)
        assert len(pageLinks) == len(set(pageLinks))
        accumulatedLinks.extend(pageLinks)
        pageMemberships = {
            membership["experience"]["id"]: membership
            for membership in payload["memberships"]
        }
        assert len(pageMemberships) == len(payload["memberships"])
        for experienceId, membership in pageMemberships.items():
            assert experienceId in pageIds
            assert experienceId not in accumulatedMemberships
            assert membership["experience"]["kind"] == "derived"
            associationKeys = [
                (
                    association["tag"]["id"],
                    association["relation"],
                    association["reason"],
                )
                for association in membership["associations"]
            ]
            assert associationKeys == sorted(
                associationKeys, key=lambda key: (key[0], key[1], key[2] or ""),
            )
            assert len(associationKeys) == len(set(associationKeys))
            accumulatedMemberships[experienceId] = set(associationKeys)
        if offset == 0:
            assert {node["kind"] for node in payload["nodes"]} == {"tag", "derived"}
            assert payload["links"]
        offset += 2

    assert len(accumulatedNodes) == total
    assert seenNodes == expectedNodes
    assert len(accumulatedLinks) == len(expectedEdges)
    assert set(accumulatedLinks) == expectedEdges
    assert set(accumulatedMemberships) == set(expectedMemberships)
    assert accumulatedMemberships == expectedMemberships


def test_focused_graph_memberships_keep_complete_tag_associations(tmp_path):
    seed = KnowledgeLibrary(tmp_path / "seedFocus")
    focus = seed.graph.createTag("focus")
    alpha = seed.graph.createTag("alpha")
    beta = seed.graph.createTag("beta")
    builder = seed.graph.createExperienceBuilder()

    def create(title, associations):
        return builder.createDerived(
            None,
            {
                "title": title,
                "cue": "cue",
                "conclusion": "conclusion",
                "desc": "description",
                "tagAsso": [
                    {"tag": tag.name, "relation": "Primary", "reason": reason}
                    for tag, reason in associations
                ],
            },
        )

    first = create("first", [(focus, "shared"), (alpha, "first only")])
    second = create("second", [(focus, "shared"), (beta, "second only")])
    unlabelled = create("unlabelled", [])
    contents = seed.serialize()
    library = tmp_path / "library"
    writeLibrary(library, contents)
    config = writeConfig(tmp_path, library)
    client = TestClient(create_app(config.configFile))
    snapshotId = client.get("/api/overview").json()["snapshotId"]

    def associationsOf(payload, experienceId):
        memberships = [
            membership for membership in payload["memberships"]
            if membership["experience"]["id"] == experienceId
        ]
        assert len(memberships) == 1
        return {
            (association["tag"]["id"], association["relation"], association["reason"])
            for association in memberships[0]["associations"]
        }

    focusedTag = client.get(
        "/api/graph", params={"snapshot": snapshotId, "focus": focus.id},
    ).json()
    assert {node["id"] for node in focusedTag["nodes"]} == {focus.id, first.id, second.id}
    assert associationsOf(focusedTag, first.id) == {
        (focus.id, "Primary", "shared"),
        (alpha.id, "Primary", "first only"),
    }
    assert associationsOf(focusedTag, second.id) == {
        (focus.id, "Primary", "shared"),
        (beta.id, "Primary", "second only"),
    }
    assert associationsOf(focusedTag, first.id) != associationsOf(focusedTag, second.id)

    focusedExperience = client.get(
        "/api/graph", params={"snapshot": snapshotId, "focus": first.id},
    ).json()
    assert associationsOf(focusedExperience, first.id) == {
        (focus.id, "Primary", "shared"),
        (alpha.id, "Primary", "first only"),
    }

    full = client.get("/api/graph", params={"snapshot": snapshotId}).json()
    assert associationsOf(full, unlabelled.id) == set()


def _writeWorkLog(config, records):
    logs = config.getPath("logs")
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / "20260104T000000.000000Z.log"
    lines = []
    for index, record in enumerate(records, start=1):
        event, data, *rest = record
        lines.append(json.dumps({
            "timestamp": f"2026-01-04T00:00:{index:02d}.000Z",
            "level": "INFO", "owner": "fixture",
            "message": rest[0] if rest else "Run state published",
            "event": event, "runId": "run-work", "invocationId": "invocation-work",
            "seq": index, "data": data,
        }, ensure_ascii=False) + "\n")
    path.write_text("".join(lines), encoding="utf-8")


def test_monitor_endpoints_return_business_events_only(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = writeConfig(tmp_path, library)
    technical = [
        ("state_changed", {
            "from": {"status": "running", "activity": "edit_facts", "action": "edit_description"},
            "to": {"status": "running", "activity": "edit_facts", "action": "edit_description"},
            "trigger": "checkpoint_updated", "current": {}, "progress": {},
        })
        for _ in range(30)
    ]
    records = [
        *technical,
        ("state_changed", {
            "from": {"status": "running", "activity": "edit_facts", "action": "edit_description"},
            "to": {"status": "running", "activity": "edit_facts", "action": "edit_description"},
            "trigger": "task_consumed", "progress": {},
            "current": {"lastTaskId": "task-1", "lastItemId": "exp-a"},
        }),
        ("workflow_work_completed", {
            "activity": "edit_facts", "action": "edit_description", "itemId": "exp-a",
        }, "已更新事实 A"),
        ("workflow_state_completed", {
            "activity": "edit_facts", "action": "edit_description",
        }),
        ("run_finished", {
            "from": {"status": "running", "activity": "edit_facts", "action": "edit_description"},
            "to": {"status": "succeeded", "activity": "edit_facts", "action": "edit_description"},
            "trigger": "scope_closed",
            "current": {"processingStage": "confirming_commit"}, "progress": {}, "reason": None,
        }),
    ]
    _writeWorkLog(config, records)
    client = TestClient(create_app(config.configFile))

    overview = client.get("/api/overview").json()
    events = overview["events"]
    assert [event["event"] for event in events] == [
        "run_finished", "workflow_state_completed", "workflow_work_completed",
    ]
    assert all(event["message"] != "Run state published" for event in events)
    assert not any(event["trigger"] == "task_consumed" for event in events)

    detail = client.get(f"/api/runs/{overview['run']['runId']}").json()
    assert [event["event"] for event in detail["events"]] == [
        "run_finished", "workflow_state_completed", "workflow_work_completed",
    ]
    assert not any(event["trigger"] == "checkpoint_updated" for event in detail["events"])


def test_relative_library_matches_an_absolute_checkpoint_root(
    tmp_path, monkeypatch,
):
    library = tmp_path / "library"
    before, after, _, _ = buildContents()
    writeLibrary(library, after)
    values = Config.defaults()
    values["paths"].update({
        "library": "library",
        "logs": str(tmp_path / "logs"),
        "state": str(tmp_path / "state.json"),
    })
    config = Config(tmp_path / "config.json", values)
    config.save()
    makeCheckpoint(
        tmp_path, config, after, before,
        libraryRoot=str(library.resolve()),
    )
    monkeypatch.chdir(tmp_path)

    payload = TestClient(create_app(config.configFile)).get("/api/overview").json()

    assert not any("different library root" in issue for issue in payload["issues"])
    assert payload["source"]["library"] == "library"
    assert payload["snapshotId"]
