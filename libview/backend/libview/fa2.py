#!/usr/bin/env python3
"""Final self-contained FA2 backend.

Single-file submission.  Dependencies: ``networkx`` and ``numpy`` only.

Pipeline
--------
1. One tuned FA2 configuration with fixed 740-iteration budget, scaled edge
   weights and degree masses. Graphs with fewer than three nodes retain the
   small-graph fallback, also capped at 740 iterations.
2. Multi-component handling: every connected component is laid out on its
   own, normalised to a common nearest-neighbour spacing, and packed with a
   port of OGDF's tile-to-rows packer.
3. Adaptive packing gap: five scaled candidate borders are compared using
   the same graph-intrinsic objective and the tuned page ratio.

Contract: ``layout(graph, seed=7) -> {node: np.ndarray([x, y]), ...}``.
``layout_hyperedges(tag_positions, groups, initial, ...)`` is the exp-only
second stage used by LayoutService; it never moves or mutates tag anchors.
"""

from __future__ import annotations

import math

import networkx as nx
import numpy as np

# =============================================================================
# ForceAtlas2 (NumPy re-implementation of networkx.forceatlas2_layout)
# =============================================================================


def _forceatlas2_layout(
    G,
    pos=None,
    *,
    max_iter=100,
    jitter_tolerance=1.0,
    scaling_ratio=2.0,
    gravity=1.0,
    distributed_action=False,
    strong_gravity=False,
    node_mass=None,
    node_size=None,
    weight=None,
    linlog=False,
    seed=None,
    dim=2,
):
    if len(G) == 0:
        return {}

    if pos is None:
        pos = nx.random_layout(G, dim=dim, seed=seed)
        pos_arr = np.array(list(pos.values()))
    elif len(pos) == len(G):
        pos_arr = np.array([pos[node].copy() for node in G])
    else:
        pos_init = np.array(list(pos.values()))
        max_pos = pos_init.max(axis=0)
        min_pos = pos_init.min(axis=0)
        dim = max_pos.size
        rng = seed if isinstance(seed, np.random.RandomState) else np.random.RandomState(seed)
        pos_arr = min_pos + rng.rand(len(G), dim) * (max_pos - min_pos)
        for idx, node in enumerate(G):
            if node in pos:
                pos_arr[idx] = pos[node].copy()

    mass = np.zeros(len(G))
    size = np.zeros(len(G))

    adjust_sizes = False
    if node_size is None:
        node_size = {}
    else:
        adjust_sizes = True

    if node_mass is None:
        node_mass = {}

    for idx, node in enumerate(G):
        mass[idx] = node_mass.get(node, G.degree(node) + 1)
        size[idx] = node_size.get(node, 1)

    n = len(G)
    gravities = np.zeros((n, dim))
    attraction = np.zeros((n, dim))
    repulsion = np.zeros((n, dim))
    A = nx.to_numpy_array(G, weight=weight)

    def estimate_factor(n, swing, traction, speed, speed_efficiency, jitter_tolerance):
        opt_jitter = 0.05 * np.sqrt(n)
        min_jitter = np.sqrt(opt_jitter)
        max_jitter = 10
        min_speed_efficiency = 0.05

        other = min(max_jitter, opt_jitter * traction / n**2)
        jitter = jitter_tolerance * max(min_jitter, other)

        if swing / traction > 2.0:
            if speed_efficiency > min_speed_efficiency:
                speed_efficiency *= 0.5
            jitter = max(jitter, jitter_tolerance)
        if swing == 0:
            target_speed = np.inf
        else:
            target_speed = jitter * speed_efficiency * traction / swing

        if swing > jitter * traction:
            if speed_efficiency > min_speed_efficiency:
                speed_efficiency *= 0.7
        elif speed < 1000:
            speed_efficiency *= 1.3

        max_rise = 0.5
        speed = speed + min(target_speed - speed, max_rise * speed)
        return speed, speed_efficiency

    speed = 1
    speed_efficiency = 1
    swing = 1
    traction = 1
    for _ in range(max_iter):
        diff = pos_arr[:, None] - pos_arr[None]
        distance = np.linalg.norm(diff, axis=-1)

        if linlog:
            attraction = -np.log(1 + distance) / distance
            np.fill_diagonal(attraction, 0)
            attraction = np.einsum("ij, ij -> ij", attraction, A)
            attraction = np.einsum("ijk, ij -> ik", diff, attraction)
        else:
            attraction = -np.einsum("ijk, ij -> ik", diff, A)

        if distributed_action:
            attraction /= mass[:, None]

        tmp = mass[:, None] @ mass[None]
        if adjust_sizes:
            distance += -size[:, None] - size[None]

        d2 = distance**2
        np.fill_diagonal(tmp, 0)
        np.fill_diagonal(d2, 1)
        factor = (tmp / d2) * scaling_ratio
        repulsion = np.einsum("ijk, ij -> ik", diff, factor)

        pos_centered = pos_arr - np.mean(pos_arr, axis=0)
        if strong_gravity:
            gravities = -gravity * mass[:, None] * pos_centered
        else:
            with np.errstate(divide="ignore", invalid="ignore"):
                unit_vec = pos_centered / np.linalg.norm(pos_centered, axis=-1)[:, None]
            unit_vec = np.nan_to_num(unit_vec, nan=0)
            gravities = -gravity * mass[:, None] * unit_vec

        update = attraction + repulsion + gravities

        swing += (mass * np.linalg.norm(pos_arr - update, axis=-1)).sum()
        traction += (0.5 * mass * np.linalg.norm(pos_arr + update, axis=-1)).sum()

        speed, speed_efficiency = estimate_factor(
            n, swing, traction, speed, speed_efficiency, jitter_tolerance
        )

        if adjust_sizes:
            df = np.linalg.norm(update, axis=-1)
            swinging = mass * df
            factor = 0.1 * speed / (1 + np.sqrt(speed * swinging))
            factor = np.minimum(factor * df, 10.0 * np.ones(df.shape)) / df
        else:
            swinging = mass * np.linalg.norm(update, axis=-1)
            factor = speed / (1 + np.sqrt(speed * swinging))

        factored_update = update * factor[:, None]
        pos_arr += factored_update
        if abs(factored_update).sum() < 1e-10:
            break

    return dict(zip(G, pos_arr))


# =============================================================================
# FA2 reference configurations and intrinsic objective
# =============================================================================

_FA2_CONFIGS = (
    (5.8655, 1.6326, 745, 0.822),
    (5.9060, 1.6010, 740, 0.830),
)

_TARGETS = {
    "cross": 8.008, "local": 0.200, "grid": 0.800,
    "edge": 0.300, "bad": 0.700,
}
_WEIGHTS = {
    "cross": (0.27, 1.5), "local": (0.07, 2.0), "grid": (0.07, 1.5),
    "edge": (0.09, 1.5), "bad": (0.24, 2.0),
}


def _scaled_graph(graph, power=0.5):
    g = graph.copy()
    for _, _, data in g.edges(data=True):
        data["weight"] = float(max(data.get("weight", 1.0), 1e-12) ** power)
    return g


def _normalize(raw, names):
    arr = np.asarray([raw[n] for n in names], float)
    arr = arr - arr.mean(axis=0)
    span = float(np.ptp(arr, axis=0).max())
    if span > 1e-12:
        arr = arr / span
    return arr


def _grid_cv(pts):
    n = len(pts)
    if n == 0:
        return 0.0
    k = max(2, int(math.ceil(math.sqrt(n))))
    low = pts.min(axis=0)
    span = max(float(np.ptp(pts, axis=0).max()), 1e-9)
    cells = np.floor((pts - low) / span * k).astype(int)
    cells = np.clip(cells, 0, k - 1)
    counts = np.zeros((k, k))
    np.add.at(counts, (cells[:, 0], cells[:, 1]), 1)
    mean = counts.mean()
    return float(counts.std() / mean) if mean > 0 else float("inf")


def _silhouette_badness(pts, names, graph):
    try:
        communities = list(nx.community.greedy_modularity_communities(graph))
    except Exception:
        return 1.0
    if not communities:
        return 1.0
    community_of = {node: i for i, group in enumerate(communities) for node in group}
    ids = np.asarray([community_of.get(n, -1) for n in names])
    dist = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=2)
    scores = []
    for i in range(len(names)):
        own = ids == ids[i]
        own[i] = False
        if not own.any():
            continue
        a = float(dist[i, own].mean())
        others = [float(dist[i, ids == c].mean())
                  for c in set(ids.tolist()) - {int(ids[i])} if (ids == c).any()]
        if not others:
            continue
        b = min(others)
        denom = max(a, b)
        scores.append(0.0 if denom <= 1e-12 else (b - a) / denom)
    silhouette = float(np.mean(scores)) if scores else 0.0
    return 1.0 - silhouette


_CROSS_CHUNK = 256


def _edge_context(graph):
    """Store indexed edges; disjoint edge pairs are streamed on demand."""
    names = list(graph.nodes())
    index = {name: i for i, name in enumerate(names)}
    edges = [(index[u], index[v]) for u, v in graph.edges()]
    arr = np.asarray(edges, int) if edges else np.zeros((0, 2), int)
    return {"names": names, "index": index, "edges": edges, "arr": arr}


def _disjoint_edge_blocks(arr):
    """Yield disjoint edge-index pairs in bounded-memory blocks."""
    n = len(arr)
    if n < 2:
        return
    chunk = _CROSS_CHUNK
    a, b = arr[:, 0], arr[:, 1]
    for start in range(0, n, chunk):
        stop = min(start + chunk, n)
        ai, bi = a[start:stop], b[start:stop]
        for other in range(start, n, chunk):
            other_stop = min(other + chunk, n)
            aj, bj = a[other:other_stop], b[other:other_stop]
            disjoint = ((ai[:, None] != aj[None, :])
                        & (ai[:, None] != bj[None, :])
                        & (bi[:, None] != aj[None, :])
                        & (bi[:, None] != bj[None, :]))
            if other == start:
                disjoint &= np.triu(np.ones(disjoint.shape, dtype=bool), 1)
            rows, cols = np.nonzero(disjoint)
            if rows.size:
                yield start + rows, other + cols


def _cross_count(pts, context):
    arr = context["arr"]
    if len(arr) == 0:
        return 0

    def orient(o, u, v):
        return ((u[:, 0] - o[:, 0]) * (v[:, 1] - o[:, 1])
                - (u[:, 1] - o[:, 1]) * (v[:, 0] - o[:, 0]))

    total = 0
    for ii, jj in _disjoint_edge_blocks(arr):
        p1, p2 = pts[arr[ii, 0]], pts[arr[ii, 1]]
        p3, p4 = pts[arr[jj, 0]], pts[arr[jj, 1]]
        ab1, ab2 = orient(p1, p2, p3), orient(p1, p2, p4)
        cd1, cd2 = orient(p3, p4, p1), orient(p3, p4, p2)
        total += int(np.count_nonzero(
            (ab1 * ab2 < -1e-11) & (cd1 * cd2 < -1e-11)))
    return total


def _intrinsic_objective(raw, graph, context=None):
    names = list(graph.nodes())
    if len(names) < 3:
        return -float("inf")
    context = context or _edge_context(graph)
    pts = _normalize(raw, names)

    dist = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=2)
    np.fill_diagonal(dist, np.inf)
    nearest = dist.min(axis=1)
    local = float(nearest.std() / nearest.mean()) if nearest.mean() > 0 else 1e9

    edges = context["edges"]
    if edges:
        lengths = np.asarray([np.linalg.norm(pts[a] - pts[b]) for a, b in edges])
        edge = float(lengths.std() / lengths.mean()) if lengths.mean() > 0 else 1e9
        cross = _cross_count(pts, context) / max(len(edges), 1)
    else:
        edge, cross = 1e9, 0.0

    values = {
        "cross": cross,
        "local": local,
        "grid": _grid_cv(pts),
        "edge": edge,
    }
    penalty = 0.0
    for key, value in values.items():
        weight, harshness = _WEIGHTS[key]
        target = _TARGETS[key]
        excess = max(0.0, value / target - 1.0)
        penalty += weight * harshness * excess
    return -penalty


def _penalty_values(cross, local, grid, edge):
    values = {"cross": cross, "local": local, "grid": grid, "edge": edge}
    penalty = 0.0
    for key, value in values.items():
        weight, harshness = _WEIGHTS[key]
        target = _TARGETS[key]
        excess = max(0.0, value / target - 1.0)
        penalty += weight * harshness * excess
    return penalty


def _packing_penalty(candidate, graph, context, fixed_cross, fixed_edge):
    names = list(graph.nodes())
    pts = _normalize(candidate, names)
    dist = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=2)
    np.fill_diagonal(dist, np.inf)
    nearest = dist.min(axis=1)
    local = float(nearest.std() / nearest.mean()) if nearest.mean() > 0 else 1e9
    return -_penalty_values(fixed_cross, local, _grid_cv(pts), fixed_edge)


def _run_config(graph, seed, scaling_ratio, gravity, max_iter, jitter_tolerance):
    g = _scaled_graph(graph)
    mass = {node: math.sqrt(g.degree(node) + 1.0) for node in g.nodes()}
    return _forceatlas2_layout(
        g, seed=seed, max_iter=max_iter, jitter_tolerance=jitter_tolerance,
        scaling_ratio=scaling_ratio, gravity=gravity, strong_gravity=True,
        node_mass=mass, weight="weight",
    )


def _params_layout(graph, seed=7, context=None):
    nodes = list(graph.nodes())
    if len(nodes) < 3:
        scaling_ratio, gravity, _, jitter_tolerance = _FA2_CONFIGS[0]
        raw = _run_config(graph, seed, scaling_ratio, gravity, 740, jitter_tolerance)
        return {node: np.asarray(raw[node], float) for node in nodes}

    scaled = _scaled_graph(graph, power=0.17076331)
    mass = {node: (scaled.degree(node) + 1.0) ** 0.03458912 for node in scaled}
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        raw = _forceatlas2_layout(
            scaled, seed=seed, max_iter=740, jitter_tolerance=0.29271761,
            scaling_ratio=2.20354228, gravity=5.0, strong_gravity=True,
            node_mass=mass, weight="weight",
        )
    return {node: np.asarray(raw[node], float) for node in nodes}


# =============================================================================
# TileToRowsCCPacker (port of ogdf/packing/TileToRowsCCPacker.cpp)
# =============================================================================


def _update_max(current, value):
    return value if value > current else current


def _ogdf_quicksort_int(a, p_l, p_r, less):
    s = p_r - p_l
    if s < 40:
        for p_i in range(p_l + 1, p_r + 1):
            v = a[p_i]
            p_j = p_i
            while True:
                p_j -= 1
                if p_j < p_l:
                    break
                if not less(v, a[p_j]):
                    break
                a[p_j + 1] = a[p_j]
            a[p_j + 1] = v
        return

    p_i = p_l
    p_j = p_r
    x = a[p_l + (s >> 1)]

    while True:
        while less(a[p_i], x):
            p_i += 1
        while less(x, a[p_j]):
            p_j -= 1
        if p_i <= p_j:
            a[p_i], a[p_j] = a[p_j], a[p_i]
            p_i += 1
            p_j -= 1
        if p_i > p_j:
            break

    if p_l < p_j:
        _ogdf_quicksort_int(a, p_l, p_j, less)
    if p_i < p_r:
        _ogdf_quicksort_int(a, p_i, p_r, less)


class _RowInfo:
    __slots__ = ("boxes", "max_height", "width")

    def __init__(self):
        self.boxes = []
        self.max_height = 0.0
        self.width = 0.0


def _find_best_row(row, n_rows, page_ratio, rect):
    total_width = 0.0
    total_height = 0.0

    for i in range(n_rows):
        r = row[i]
        total_width = _update_max(total_width, r.width)
        total_height += r.max_height

    best_row = -1
    total_width = _update_max(total_width, rect[0])
    total_height += rect[1]

    best_area = max(
        page_ratio * total_height * total_height,
        total_width * total_width / page_ratio,
    )

    for i in range(n_rows):
        r = row[i]
        w = r.width + rect[0]
        h = max(r.max_height, rect[1])
        area = max(page_ratio * h * h, w * w / page_ratio)
        if area < best_area:
            best_area = area
            best_row = i

    return best_row


def _tile_to_rows_cc_packer(box, page_ratio):
    n = len(box)
    n_rows = 0
    row = [_RowInfo() for _ in range(n)]

    sorted_indices = list(range(n))
    _ogdf_quicksort_int(
        sorted_indices,
        0,
        n - 1,
        lambda i, j: -box[i][1] < -box[j][1],
    )

    for sorted_index in sorted_indices:
        best_row = _find_best_row(row, n_rows, page_ratio, box[sorted_index])
        if best_row < 0:
            r = row[n_rows]
            n_rows += 1
            r.boxes.append(sorted_index)
            r.max_height = box[sorted_index][1]
            r.width = box[sorted_index][0]
        else:
            r = row[best_row]
            r.boxes.append(sorted_index)
            r.max_height = _update_max(r.max_height, box[sorted_index][1])
            r.width += box[sorted_index][0]

    offset = [(0.0, 0.0) for _ in range(n)]
    y = 0.0
    for i in range(n_rows):
        r = row[i]
        x = 0.0
        for j in r.boxes:
            offset[j] = (x, y)
            x += box[j][0]
        y += r.max_height

    return offset


# =============================================================================
# Single-file adaptive layout
# =============================================================================

_BORDERS = tuple(border * 0.95855603 for border in (0.5, 1.0, 2.0, 3.0, 4.0))
_BORDER_TOL = 0.0


def _nn_scale(pts):
    if len(pts) < 2:
        return 1.0
    dist = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=2)
    np.fill_diagonal(dist, np.inf)
    value = float(np.median(dist.min(axis=1)))
    return value if value > 1e-12 else 1.0


def _component_blobs(graph, seed):
    comps = sorted(nx.connected_components(graph), key=len, reverse=True)
    blobs = []
    for comp in comps:
        names = sorted(comp)
        raw = _params_layout(graph.subgraph(comp).copy(), seed=seed)
        pts = np.asarray([raw[name] for name in names], float)
        if len(names) > 1:
            pts = pts / _nn_scale(pts)
        else:
            pts = pts * 0.0
        low = pts.min(axis=0)
        high = pts.max(axis=0)
        blobs.append((names, pts, low, high))
    return comps, blobs


def _pack_blobs(blobs, border):
    boxes = [(high[0] - low[0] + border, high[1] - low[1] + border)
             for _, _, low, high in blobs]
    offsets = _tile_to_rows_cc_packer(boxes, 1.00156963)
    out = {}
    for (names, pts, low, _), (ox, oy) in zip(blobs, offsets):
        shifted = pts - low + np.asarray([ox + border / 2.0, oy + border / 2.0])
        for name, point in zip(names, shifted):
            out[name] = point
    return out


def layout(graph, seed=7):
    nodes = list(graph.nodes())
    if len(nodes) < 3:
        return _params_layout(graph, seed=seed)

    context = _edge_context(graph)
    comps = sorted(nx.connected_components(graph), key=len, reverse=True)
    if len(comps) <= 1:
        return _params_layout(graph, seed=seed, context=context)

    _, blobs = _component_blobs(graph, seed)

    reference = _pack_blobs(blobs, _BORDERS[0])
    ref_names = list(graph.nodes())
    ref_pts = _normalize(reference, ref_names)
    ref_edges = context["edges"]
    if ref_edges:
        ref_lengths = np.asarray([np.linalg.norm(ref_pts[a] - ref_pts[b])
                                  for a, b in ref_edges])
        fixed_edge = float(ref_lengths.std() / ref_lengths.mean())             if ref_lengths.mean() > 0 else 1e9
    else:
        fixed_edge = 1e9
    fixed_cross = _cross_count(ref_pts, context) / max(len(ref_edges), 1)

    candidates = []
    for border in _BORDERS:
        candidate = _pack_blobs(blobs, border)
        penalty = _packing_penalty(candidate, graph, context,
                                   fixed_cross, fixed_edge)
        candidates.append((border, penalty, candidate))

    best_penalty = max(penalty for _, penalty, _ in candidates)
    # Prefer the smallest gap that is within tolerance of the best penalty:
    # this keeps clusters compact instead of always taking the largest border.
    for _, penalty, candidate in candidates:
        if penalty >= best_penalty - _BORDER_TOL:
            return candidate
    return _pack_blobs(blobs, _BORDERS[0])


# Exp-only refinement. Tag coordinates are immutable anchors; work budget is fixed.
HYPEREDGE_STEPS = 24


def _local_pairs(points, radius, fixed=None):
    other = points if fixed is None else fixed
    cells = {}
    for j, (x, y) in enumerate(other):
        cells.setdefault((math.floor(x / radius), math.floor(y / radius)), []).append(j)
    for i, (x, y) in enumerate(points):
        cx, cy = math.floor(x / radius), math.floor(y / radius)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in cells.get((cx + dx, cy + dy), ()):
                    if fixed is not None or i < j:
                        yield i, j


def layout_hyperedges(tag_positions, groups, initial, *, exp_gap=.5, tag_gap=.66481209,
                      repulsion_strength=3., anchor_strength=.2, max_displacement=.8):
    """Refine exp positions only, in median-tag-spacing units, using local repulsion.

    Inputs are not mutated. ``initial`` and the returned map use complete tag tuples
    as keys. There is no tag feedback, global exp all-pairs force or crossing-force
    pass; actual spoke crossings are evaluated by the offline tuning script.
    """
    values = (exp_gap, tag_gap, anchor_strength, max_displacement)
    if any(not math.isfinite(value) or value <= 0 for value in values):
        raise ValueError("hyperedge geometry parameters must be finite and positive")
    if not math.isfinite(repulsion_strength) or repulsion_strength < 0:
        raise ValueError("repulsion strength must be finite and nonnegative")
    keys = sorted(groups)
    if not keys:
        return {}
    if set(initial) != set(keys) or any(not key or not set(key) <= set(tag_positions) for key in keys):
        raise ValueError("hyperedge anchors do not match tag memberships")
    tags = np.asarray([tag_positions[node] for node in sorted(tag_positions)], dtype=float)
    anchors = np.asarray([initial[key] for key in keys], dtype=float)
    if tags.shape[1:] != (2,) or anchors.shape != (len(keys), 2) or not np.isfinite(tags).all() or not np.isfinite(anchors).all():
        raise ValueError("expected finite 2-D positions")
    if repulsion_strength == 0:
        return {key: anchors[i].copy() for i, key in enumerate(keys)}
    scale = _nn_scale(tags)
    origin = tags.mean(axis=0)
    tags = (tags - origin) / scale
    anchors = (anchors - origin) / scale
    points = anchors.copy()

    for _ in range(HYPEREDGE_STEPS):
        force = -anchor_strength * (points - anchors)
        for fixed, gap in ((None, exp_gap), (tags, tag_gap)):
            pairs = np.asarray(list(_local_pairs(points, gap, fixed)), dtype=int).reshape(-1, 2)
            if not len(pairs):
                continue
            i, j = pairs.T
            other = points if fixed is None else fixed
            delta = points[i] - other[j]
            distances = np.linalg.norm(delta, axis=1)
            directions = delta / np.maximum(distances, 1e-12)[:, None]
            coincident = distances < 1e-12
            angle = ((i[coincident] + 1) * 137 + (j[coincident] + 1 + (0 if fixed is None else len(points))) * 71) * math.pi / 180.
            directions[coincident] = np.column_stack((np.cos(angle), np.sin(angle)))
            values = repulsion_strength * np.maximum(0., gap - distances)[:, None] * directions
            np.add.at(force, i, values)
            if fixed is None:
                np.add.at(force, j, -values)
        step = force * .2
        lengths = np.linalg.norm(step, axis=1)
        step *= np.minimum(1., .04 / np.maximum(lengths, 1e-12))[:, None]
        proposed = points + step
        offset = proposed - anchors
        lengths = np.linalg.norm(offset, axis=1)
        proposed = anchors + offset * np.minimum(1., max_displacement / np.maximum(lengths, 1e-12))[:, None]
        movement = np.max(np.linalg.norm(proposed - points, axis=1))
        points = proposed
        if movement < 1e-5:
            break
    return {key: points[i] * scale + origin for i, key in enumerate(keys)}
