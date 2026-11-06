"""Deterministic server-side graph layout.

The layout algorithm is the Python/NumPy reference implementation; browsers
only render the returned coordinates.
"""

from __future__ import annotations

from collections import OrderedDict, defaultdict
import hashlib
import json
import math
import threading

import networkx as nx
import numpy as np

from . import fa2
from .monitor import ApiError

_CACHE_SIZE = 8
_TAG_HEIGHT = 44
_TAG_MIN_WIDTH = 100
_TAG_MAX_WIDTH = 230
_DEFAULT_SPACING = 220
_SINGLE_TAG_OFFSET = 140
_DENSITY_PADDING = 16
_DENSITY_MAX_SCALE = 4
_CANVAS_WIDTH = 960
_CANVAS_HEIGHT = 640


def _tag_width(title: str) -> int:
    units = 0.0
    for char in title:
        code = ord(char)
        units += 1.0 if 0x2E80 <= code <= 0x9FFF or 0xFF00 <= code <= 0xFFEF else 0.56
    return round(min(_TAG_MAX_WIDTH, max(_TAG_MIN_WIDTH, units * 12.5 + 36)))


def _tag_radius(title: str) -> float:
    return math.hypot(_tag_width(title) / 2, _TAG_HEIGHT / 2)


def _hash_angle(value: str) -> float:
    state = 2166136261
    for char in value:
        state ^= ord(char)
        state = (state * 16777619) & 0xFFFFFFFF
    return (state % 360) * (math.pi / 180)


def _hyperedge_id(tag_ids: tuple[str, ...]) -> str:
    return "hyperedge:" + "".join(f"{len(tag)}:{tag}" for tag in tag_ids)


def _build_groups(nodes: list, links: list):
    kind = {node["id"]: node["kind"] for node in nodes}
    titles = {node["id"]: node["title"] for node in nodes}
    experience_tags: dict[str, set[str]] = defaultdict(set)
    tag_ids = sorted(node["id"] for node in nodes if node["kind"] == "tag")
    for link in links:
        source_kind = kind.get(link["source"])
        target_kind = kind.get(link["target"])
        source_is_tag = source_kind == "tag"
        target_is_tag = target_kind == "tag"
        source_is_experience = source_kind in {"fact", "derived"}
        target_is_experience = target_kind in {"fact", "derived"}
        if source_is_tag and target_is_experience:
            experience_tags[link["target"]].add(link["source"])
        elif target_is_tag and source_is_experience:
            experience_tags[link["source"]].add(link["target"])
    groups: dict[tuple[str, ...], int] = defaultdict(int)
    for tags in experience_tags.values():
        if tags:
            groups[tuple(sorted(tags))] += 1
    return tag_ids, titles, groups


def _projection(tag_ids: list[str], groups: dict[tuple[str, ...], int]):
    graph = nx.Graph()
    graph.add_nodes_from(tag_ids)
    for tags, count in groups.items():
        if len(tags) < 2:
            continue
        weight = count / (len(tags) - 1)
        for left in range(len(tags)):
            for right in range(left + 1, len(tags)):
                a, b = tags[left], tags[right]
                if graph.has_edge(a, b):
                    graph[a][b]["weight"] += weight
                else:
                    graph.add_edge(a, b, weight=weight)
    return graph


def _nearest_neighbor_scale(points: np.ndarray) -> float:
    if len(points) < 2:
        return 1.0
    diff = points[:, None, :] - points[None, :, :]
    distances = np.linalg.norm(diff, axis=2)
    np.fill_diagonal(distances, np.inf)
    value = float(np.median(distances.min(axis=1)))
    return value if value > 1e-12 else 1.0


def _density_scale(
    points: list[tuple[float, float, float, float]],
    groups: dict[tuple[str, ...], int],
    tag_ids: list[str],
) -> float:
    position_factor = 1.0
    if len(points) >= 2:
        worst = 1.0
        for left in range(len(points)):
            ax, ay, ahw, ahh = points[left]
            for right in range(left + 1, len(points)):
                bx, by, bhw, bhh = points[right]
                dx, dy = bx - ax, by - ay
                distance = math.hypot(dx, dy)
                if distance <= 1e-9:
                    worst = _DENSITY_MAX_SCALE
                    continue
                ux, uy = dx / distance, dy / distance
                reach_a = 1.0 / math.hypot(ux / ahw, uy / ahh)
                reach_b = 1.0 / math.hypot(ux / bhw, uy / bhh)
                worst = max(
                    worst,
                    (reach_a + reach_b + _DENSITY_PADDING) / distance,
                )
        position_factor = worst

    parent = {tag: tag for tag in tag_ids}

    def find(tag: str) -> str:
        root = tag
        while parent[root] != root:
            root = parent[root]
        while parent[tag] != root:
            parent[tag], tag = root, parent[tag]
        return root

    def union(a: str, b: str) -> None:
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[root_b] = root_a

    for tags in groups:
        for tag in tags[1:]:
            union(tags[0], tag)
    tag_counts: dict[str, int] = defaultdict(int)
    for tag in tag_ids:
        tag_counts[find(tag)] += 1
    edge_counts: dict[str, int] = defaultdict(int)
    for tags in groups:
        if tags:
            edge_counts[find(tags[0])] += 1
    densest = max(
        (edge_counts[root] / count for root, count in tag_counts.items()),
        default=0.0,
    )
    topology_factor = 1.0 + 0.4 * max(0.0, densest - 1.0)
    return min(
        _DENSITY_MAX_SCALE,
        max(1.0, position_factor, topology_factor),
    )


class LayoutService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, list] = OrderedDict()

    def positions(self, nodes: list, links: list) -> list:
        payload = {"nodes": nodes, "links": links}
        text = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        key = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached

        try:
            positions = self._layout(nodes, links)
        except (ValueError, KeyError, TypeError):
            raise ApiError(400, "Layout graph is invalid") from None

        with self._lock:
            self._cache[key] = positions
            self._cache.move_to_end(key)
            while len(self._cache) > _CACHE_SIZE:
                self._cache.popitem(last=False)
        return positions

    def _layout(self, nodes: list, links: list) -> list:
        tag_ids, titles, groups = _build_groups(nodes, links)
        if not tag_ids:
            return []
        graph = _projection(tag_ids, groups)
        raw = fa2.layout(graph, seed=7)

        points = {
            tag: np.asarray(raw[tag], dtype=float)
            for tag in tag_ids
        }
        if len(tag_ids) > 1:
            points_array = np.asarray([points[tag] for tag in tag_ids])
            largest_radius = max(_tag_radius(titles[tag]) for tag in tag_ids)
            spacing = max(_DEFAULT_SPACING, largest_radius * 2 + 60)
            scale = spacing / _nearest_neighbor_scale(points_array)
            for tag in tag_ids:
                points[tag] = points[tag] * scale
        points_array = np.asarray([points[tag] for tag in tag_ids])
        min_x, min_y = points_array.min(axis=0)
        max_x, max_y = points_array.max(axis=0)
        offset = np.asarray([
            _CANVAS_WIDTH / 2 - (min_x + max_x) / 2,
            _CANVAS_HEIGHT / 2 - (min_y + max_y) / 2,
        ])
        for tag in tag_ids:
            points[tag] = points[tag] + offset

        positions: dict[str, tuple[float, float]] = {
            tag: (float(points[tag][0]), float(points[tag][1]))
            for tag in tag_ids
        }
        for tags, _count in groups.items():
            members = [positions[tag] for tag in tags]
            if not members:
                continue
            center_x = sum(point[0] for point in members) / len(members)
            center_y = sum(point[1] for point in members) / len(members)
            hyperedge = _hyperedge_id(tags)
            if len(tags) == 1:
                angle = _hash_angle(hyperedge)
                positions[hyperedge] = (
                    center_x + math.cos(angle) * _SINGLE_TAG_OFFSET,
                    center_y + math.sin(angle) * _SINGLE_TAG_OFFSET,
                )
            else:
                positions[hyperedge] = (center_x, center_y)

        density_points = [
            (
                positions[tag][0],
                positions[tag][1],
                _tag_width(titles[tag]) / 2,
                _TAG_HEIGHT / 2,
            )
            for tag in tag_ids
        ]
        factor = _density_scale(density_points, groups, tag_ids)
        if factor > 1.001:
            center_x = sum(point[0] for point in density_points) / len(
                density_points
            )
            center_y = sum(point[1] for point in density_points) / len(
                density_points
            )
            positions = {
                node_id: (
                    center_x + (point[0] - center_x) * factor,
                    center_y + (point[1] - center_y) * factor,
                )
                for node_id, point in positions.items()
            }

        return [
            [node_id, {"x": point[0], "y": point[1]}]
            for node_id, point in sorted(positions.items())
        ]
