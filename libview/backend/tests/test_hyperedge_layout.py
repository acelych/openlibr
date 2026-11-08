from unittest.mock import patch

import numpy as np
import pytest

from libview import fa2
from libview.layout import LayoutService, _density_scale


@pytest.mark.unit
def test_density_expansion_is_capped_without_enlarging_sparse_graphs():
    groups = {("a", "b"): 1}
    crowded = [(0., 0., 50., 22.), (10., 0., 50., 22.)]
    sparse = [(0., 0., 50., 22.), (220., 0., 50., 22.)]
    assert _density_scale(crowded, groups, ["a", "b"]) == 2.
    assert _density_scale(sparse, groups, ["a", "b"]) == 1.


@pytest.mark.unit
def test_exp_only_refinement_separates_coincident_markers_without_mutating_tags():
    tags = {"a": np.array([-1., 0.]), "b": np.array([1., 0.]),
            "c": np.array([0., -1.]), "d": np.array([0., 1.])}
    groups = {("a", "b"): 1, ("c", "d"): 1}
    initial = {key: np.zeros(2) for key in groups}
    before = {key: point.copy() for key, point in tags.items()}
    result = fa2.layout_hyperedges(tags, groups, initial)
    assert np.linalg.norm(result[("a", "b")] - result[("c", "d")]) > 0
    assert all(np.array_equal(tags[key], point) for key, point in before.items())
    assert all(np.array_equal(point, np.zeros(2)) for point in initial.values())
    assert all(np.array_equal(point, fa2.layout_hyperedges(tags, groups, initial)[key]) for key, point in result.items())


@pytest.mark.unit
def test_repulsion_zero_is_exact_centroid_baseline_and_motion_is_bounded():
    tags = {"a": (0., 0.), "b": (1., 0.), "c": (0., 1.)}
    groups = {("a", "b"): 1, ("a", "c"): 1}
    initial = {key: np.zeros(2) for key in groups}
    baseline = fa2.layout_hyperedges(tags, groups, initial, repulsion_strength=0)
    assert all(np.array_equal(baseline[key], initial[key]) for key in groups)
    result = fa2.layout_hyperedges(tags, groups, initial, max_displacement=.1)
    assert all(np.linalg.norm(point) <= .1 + 1e-12 for point in result.values())


@pytest.mark.integration
def test_service_keeps_every_tag_coordinate_identical_to_centroid_pipeline():
    tags = [{"id": name, "title": name} for name in ("a", "b", "c", "d")]
    groups = [{"tagIds": ["a", "b"], "count": 1}, {"tagIds": ["c", "d"], "count": 1}]
    with patch.object(fa2, "layout_hyperedges", side_effect=lambda tags, groups, initial: initial):
        baseline = dict(LayoutService().positions(tags, groups))
    refined = dict(LayoutService().positions(tags, groups))
    assert set(baseline) == set(refined)
    for tag in tags:
        assert baseline[tag["id"]] == refined[tag["id"]]
