from __future__ import annotations

import networkx as nx
import numpy as np
import pytest

from libview import fa2

pytestmark = pytest.mark.unit


_GRAPHS = {
    "path": nx.path_graph(9),
    "complete": nx.complete_graph(8),
    "grid": nx.grid_2d_graph(3, 3),
    "star": nx.star_graph(8),
    "sparse": nx.gnp_random_graph(12, 0.18, seed=3),
    "dense": nx.gnp_random_graph(9, 0.7, seed=5),
}


def _points(count, kind):
    if kind == "random":
        return np.random.default_rng(42).normal(size=(count, 2))
    if kind == "collinear":
        x = np.linspace(0.0, 1.0, count)
        return np.column_stack([x, 0.5 * x])
    side = int(np.ceil(np.sqrt(count)))
    return np.asarray(
        [[float(i % side), float(i // side)] for i in range(count)]
    )


def _orient(origin, first, second):
    return ((first[0] - origin[0]) * (second[1] - origin[1])
            - (first[1] - origin[1]) * (second[0] - origin[0]))


def _reference_cross_count(pts, context):
    edges = context["edges"]
    total = 0
    for i in range(len(edges)):
        a, b = edges[i]
        for j in range(i + 1, len(edges)):
            c, d = edges[j]
            if len({a, b, c, d}) < 4:
                continue
            p1, p2, p3, p4 = pts[a], pts[b], pts[c], pts[d]
            ab1 = _orient(p1, p2, p3)
            ab2 = _orient(p1, p2, p4)
            cd1 = _orient(p3, p4, p1)
            cd2 = _orient(p3, p4, p2)
            if ab1 * ab2 < -1e-11 and cd1 * cd2 < -1e-11:
                total += 1
    return total


@pytest.mark.parametrize("graph_name", sorted(_GRAPHS))
@pytest.mark.parametrize("kind", ["random", "collinear", "grid"])
def test_cross_count_matches_exact_reference(graph_name, kind):
    graph = _GRAPHS[graph_name]
    context = fa2._edge_context(graph)
    pts = _points(len(graph), kind)
    assert fa2._cross_count(pts, context) == _reference_cross_count(
        pts, context
    )


@pytest.mark.parametrize("chunk", [1, 2, 3, 5])
def test_cross_count_is_identical_across_streaming_chunk_sizes(
    monkeypatch, chunk
):
    graph = nx.gnp_random_graph(14, 0.35, seed=11)
    context = fa2._edge_context(graph)
    pts = np.random.default_rng(7).normal(size=(len(graph), 2))
    expected = _reference_cross_count(pts, context)
    monkeypatch.setattr(fa2, "_CROSS_CHUNK", chunk)
    assert fa2._cross_count(pts, context) == expected


def test_cross_count_edge_cases():
    empty_context = fa2._edge_context(nx.empty_graph(4))
    assert fa2._cross_count(_points(4, "random"), empty_context) == 0

    single = nx.Graph()
    single.add_edge(0, 1)
    single_context = fa2._edge_context(single)
    assert fa2._cross_count(_points(2, "random"), single_context) == 0


def test_crossing_context_storage_is_linear_in_edges():
    graph = nx.complete_graph(40)
    edge_count = graph.number_of_edges()
    context = fa2._edge_context(graph)

    assert set(context) == {"names", "index", "edges", "arr"}
    assert "ii" not in context and "jj" not in context
    assert context["arr"].shape == (edge_count, 2)
    assert context["arr"].size == 2 * edge_count
    assert len(context["edges"]) == edge_count


def test_disjoint_pairs_stream_in_bounded_blocks(monkeypatch):
    monkeypatch.setattr(fa2, "_CROSS_CHUNK", 4)
    context = fa2._edge_context(nx.complete_graph(10))
    edges = context["edges"]

    expected = {
        (i, j)
        for i in range(len(edges))
        for j in range(i + 1, len(edges))
        if len({*edges[i], *edges[j]}) == 4
    }
    seen = []
    for ii, jj in fa2._disjoint_edge_blocks(context["arr"]):
        assert len(ii) == len(jj)
        assert len(ii) <= fa2._CROSS_CHUNK ** 2
        seen.extend(zip(ii.tolist(), jj.tolist()))

    assert len(seen) == len(expected)
    assert set(seen) == expected


@pytest.mark.parametrize("graph_name", ["complete", "grid", "sparse"])
def test_intrinsic_objective_matches_reference_crossing(graph_name):
    graph = _GRAPHS[graph_name]
    names = list(graph.nodes())
    raw = dict(zip(names, _points(len(graph), "random")))
    context = fa2._edge_context(graph)
    pts = fa2._normalize(raw, names)

    dist = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=2)
    np.fill_diagonal(dist, np.inf)
    nearest = dist.min(axis=1)
    local = (
        float(nearest.std() / nearest.mean()) if nearest.mean() > 0 else 1e9
    )

    edges = context["edges"]
    lengths = np.asarray([np.linalg.norm(pts[a] - pts[b]) for a, b in edges])
    edge = (
        float(lengths.std() / lengths.mean()) if lengths.mean() > 0 else 1e9
    )
    cross = _reference_cross_count(pts, context) / max(len(edges), 1)
    expected = -fa2._penalty_values(cross, local, fa2._grid_cv(pts), edge)

    assert fa2._intrinsic_objective(raw, graph, context) == expected
