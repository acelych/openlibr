from __future__ import annotations

import pytest

from libview.layout import LayoutService, _hyperedge_id


pytestmark = pytest.mark.unit

UNICODE_TAGS = ("tag-1", "\uE000", "\uFF21", "\U0001F600", "\U00020000")
UNICODE_HYPEREDGE = (
    "hyperedge:5:tag-11:\uE0001:\uFF211:\U0001F6001:\U00020000"
)
COLLISION_TAGS = ("1:a", "a1:b", "a", "tag:2")
COLLISION_HYPEREDGE = "hyperedge:3:1:a1:a4:a1:b5:tag:2"


def test_hyperedge_id_keeps_ascii_output():
    assert _hyperedge_id(("tag-a", "tag-b")) == "hyperedge:5:tag-a5:tag-b"


def test_hyperedge_id_counts_and_orders_code_points():
    assert _hyperedge_id(tuple(sorted(UNICODE_TAGS))) == UNICODE_HYPEREDGE


def test_layout_coordinates_include_unicode_hyperedge_id():
    service = LayoutService()
    tags = [{"id": tag, "title": tag} for tag in UNICODE_TAGS]
    groups = [{"tagIds": list(reversed(UNICODE_TAGS)), "count": 1}]

    positions = dict(service.positions(tags, groups))

    assert set(positions) == set(UNICODE_TAGS) | {UNICODE_HYPEREDGE}
    assert isinstance(positions[UNICODE_HYPEREDGE]["x"], float)
    assert isinstance(positions[UNICODE_HYPEREDGE]["y"], float)


def test_layout_coordinates_include_collision_prone_hyperedge_id():
    service = LayoutService()
    tags = [{"id": tag, "title": tag} for tag in COLLISION_TAGS]
    groups = [{"tagIds": list(reversed(COLLISION_TAGS)), "count": 1}]

    positions = dict(service.positions(tags, groups))

    assert set(positions) == set(COLLISION_TAGS) | {COLLISION_HYPEREDGE}


def test_layout_coordinates_sort_hyperedge_ids_by_code_point_order():
    service = LayoutService()
    tags = [{"id": tag, "title": tag} for tag in UNICODE_TAGS]
    groups = [{"tagIds": [tag], "count": 1} for tag in UNICODE_TAGS]

    positions = service.positions(tags, groups)

    assert [node_id for node_id, _point in positions] == [
        "hyperedge:1:\uE000",
        "hyperedge:1:\uFF21",
        "hyperedge:1:\U0001F600",
        "hyperedge:1:\U00020000",
        "hyperedge:5:tag-1",
        "tag-1",
        "\uE000",
        "\uFF21",
        "\U0001F600",
        "\U00020000",
    ]
