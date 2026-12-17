"""Layouts of the Graph page (spec: ui.md, Graph page, View; ADR 0015)."""

from factweave.domain.graph import FLAGS, PART_OF, SOURCED_FROM
from factweave.infrastructure.web.graph_layout import (
    LOOSE_PER_ROW,
    Direction,
    Point,
    echarts_edge_length,
    edge_length,
    edge_weight,
    hierarchical_positions,
)

TENDER = [
    ("consultation", "lot1"),
    ("consultation", "lot2"),
    ("lot1", "criterion_a"),
    ("lot1", "criterion_b"),
    ("lot2", "criterion_c"),
]


def keys_of(links: list[tuple[str, str]]) -> list[str]:
    return sorted({key for link in links for key in link})


def test_the_source_of_an_edge_is_left_of_its_target() -> None:
    positions = hierarchical_positions(keys_of(TENDER), TENDER)
    assert all(positions[source].x < positions[target].x for source, target in TENDER)
    assert positions["lot1"].x == positions["lot2"].x  # one layer


def test_a_skipping_edge_puts_its_target_after_the_longest_path() -> None:
    links = [("a", "b"), ("b", "c"), ("a", "c")]
    positions = hierarchical_positions(keys_of(links), links)
    assert positions["a"].x < positions["b"].x < positions["c"].x


def test_top_to_bottom_puts_the_source_above_its_target() -> None:
    positions = hierarchical_positions(keys_of(TENDER), TENDER, direction=Direction.TOP_TO_BOTTOM)
    assert all(positions[source].y < positions[target].y for source, target in TENDER)


def test_a_cycle_is_laid_out_once_and_the_same_every_time() -> None:
    links = [("a", "b"), ("b", "c"), ("c", "a"), ("c", "d")]
    positions = hierarchical_positions(keys_of(links), links)
    assert sorted(positions) == ["a", "b", "c", "d"]
    assert len(set(positions.values())) == 4  # no two nodes on the same spot
    assert positions == hierarchical_positions(list(reversed(keys_of(links))), links[::-1])
    # Outside the cycle, the edge still goes left to right.
    assert positions["c"].x < positions["d"].x


def test_two_components_do_not_overlap() -> None:
    links = [*TENDER, ("endpoint", "function"), ("function", "table")]
    positions = hierarchical_positions(keys_of(links), links)
    big = [positions[key] for key in keys_of(TENDER)]
    small = [positions[key] for key in ("endpoint", "function", "table")]
    # The largest component first, the other one in a band below it.
    assert max(point.y for point in big) < min(point.y for point in small)


def test_nodes_with_no_edge_form_a_last_block_of_rows_of_ten() -> None:
    loose = [f"loose{i:02}" for i in range(12)]
    positions = hierarchical_positions([*keys_of(TENDER), *loose], TENDER)
    linked_bottom = max(positions[key].y for key in keys_of(TENDER))
    assert all(positions[key].y > linked_bottom for key in loose)
    rows: dict[float, int] = {}
    for key in loose:
        rows[positions[key].y] = rows.get(positions[key].y, 0) + 1
    assert sorted(rows.values(), reverse=True) == [LOOSE_PER_ROW, 2]


def test_spacing_scales_every_distance() -> None:
    normal = hierarchical_positions(keys_of(TENDER), TENDER)
    double = hierarchical_positions(keys_of(TENDER), TENDER, scale=2.0)
    assert double == {key: Point(point.x * 2, point.y * 2) for key, point in normal.items()}


def test_edges_unknown_or_looping_are_ignored() -> None:
    positions = hierarchical_positions(["a", "b"], [("a", "b"), ("a", "a"), ("a", "zzz")])
    assert sorted(positions) == ["a", "b"]
    assert positions["a"].x < positions["b"].x


def test_edge_weights_and_lengths() -> None:
    assert edge_weight("HAS_LOT") == 1
    assert edge_weight(FLAGS) == 0.5
    assert edge_weight(SOURCED_FROM) == edge_weight(PART_OF) == 0
    assert edge_length(1) < edge_length(0.5) < edge_length(0)
    assert (edge_length(1), edge_length(0)) == (50, 140)
    assert edge_length(1, scale=2.0) == 2 * edge_length(1)


def test_echarts_edge_length_bounds_are_the_weights_present() -> None:
    # ECharts maps link values between the highest (short) and lowest (long) present.
    assert echarts_edge_length([1.0, 0.5, 0.0]) == [50, 140]
    assert echarts_edge_length([1.0, 0.5]) == [50, edge_length(0.5)]
    assert echarts_edge_length([1.0, 1.0]) == 50  # one weight: one length
    assert echarts_edge_length([0.0], scale=2.0) == 280
    assert echarts_edge_length([]) == 50


def test_children_sit_next_to_their_parent() -> None:
    # Vigy (1) has lots 1 (2) and 2 (3), a deadline (8) with its fragment and document,
    # an issue (7), a required document (9) and an alert. The deadline's fragment shares
    # the criteria layer: it must not split Lot 1's criteria (4, 5).
    links = [
        ("entity:1", "entity:2"),
        ("entity:1", "entity:3"),
        ("entity:2", "entity:4"),
        ("entity:2", "entity:5"),
        ("entity:3", "entity:6"),
        ("entity:1", "entity:7"),
        ("entity:1", "entity:8"),
        ("entity:1", "entity:9"),
        ("alert:1", "entity:1"),
        ("entity:8", "fragment:1"),
        ("fragment:1", "document:1"),
    ]
    positions = hierarchical_positions(keys_of(links), links)
    layer = sorted(
        ("entity:4", "entity:5", "entity:6", "fragment:1"), key=lambda key: positions[key].y
    )
    assert abs(layer.index("entity:4") - layer.index("entity:5")) == 1
