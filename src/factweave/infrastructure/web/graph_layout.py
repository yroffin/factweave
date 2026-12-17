"""Layouts of the Graph page drawing (spec: docs/specs/ui.md, Graph page, View).

`Force` is ECharts' own; this module gives it the edge weights. `Hierarchical` is
computed here, in pure Python (ADR 0015): layers along the relations, ordered to
cross less, then placed in pixels.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from factweave.domain.graph import FLAGS, PART_OF, SOURCED_FROM


class Layout(StrEnum):
    FORCE = "force"
    HIERARCHICAL = "hierarchical"


class Direction(StrEnum):
    LEFT_TO_RIGHT = "left_to_right"
    TOP_TO_BOTTOM = "top_to_bottom"


SPACING_MIN = 50
SPACING_MAX = 200
SPACING_STEP = 25
SPACING_DEFAULT = 100


@dataclass(frozen=True)
class LayoutChoice:
    """What the person chose in the Layout controls; `spacing` is a percentage."""

    layout: Layout = Layout.FORCE
    spacing: int = SPACING_DEFAULT
    direction: Direction = Direction.LEFT_TO_RIGHT

    @property
    def scale(self) -> float:
        return self.spacing / 100


@dataclass(frozen=True)
class Point:
    x: float
    y: float


# --------------------------------------------------------------------------- force

REPULSION = 140
"""Repulsion of the force layout at 100 % spacing."""
SHORT_EDGE = 50
"""Edge length of weight 1 (between entities) at 100 % spacing."""
LONG_EDGE = 140
"""Edge length of weight 0 (towards fragments and documents) at 100 % spacing."""
_WEIGHTS = {FLAGS: 0.5, SOURCED_FROM: 0.0, PART_OF: 0.0}


def edge_weight(edge_type: str) -> float:
    """1 for a relation between entities, 0.5 for an alert, 0 towards the sources."""
    return _WEIGHTS.get(edge_type, 1.0)


def edge_length(weight: float, scale: float = 1.0) -> float:
    """The length the force layout aims at for an edge of this weight."""
    return (LONG_EDGE - (LONG_EDGE - SHORT_EDGE) * weight) * scale


def echarts_edge_length(weights: Iterable[float], scale: float = 1.0) -> float | list[float]:
    """`force.edgeLength` giving each edge the length of its weight.

    ECharts maps a link `value` onto `[short, long]` relative to the values present
    (the highest value gets `short`), so the bounds are the lengths of the highest and
    lowest weights present; with one weight only, a single length."""
    present = sorted(set(weights))
    if not present:
        return edge_length(1.0, scale)
    if len(present) == 1:
        return edge_length(present[0], scale)
    return [edge_length(present[-1], scale), edge_length(present[0], scale)]


# -------------------------------------------------------------------- hierarchical

LAYER_GAP = {Direction.LEFT_TO_RIGHT: 220, Direction.TOP_TO_BOTTOM: 120}
"""Distance between two layers at 100 % spacing, along the direction."""
NODE_GAP = {Direction.LEFT_TO_RIGHT: 60, Direction.TOP_TO_BOTTOM: 180}
"""Distance between two nodes of a layer at 100 % spacing, across the direction (wide
enough for a caption when the captions sit side by side)."""
COMPONENT_GAP = 80
"""Distance between two components, and before the block of unlinked nodes."""
LOOSE_PER_ROW = 10
LOOSE_X_GAP = 200
LOOSE_Y_GAP = 60
SWEEPS = 4
"""Rounds of ordering, each one down the layers then up; a last one goes down."""


def hierarchical_positions(
    keys: Sequence[str],
    links: Iterable[tuple[str, str]],
    scale: float = 1.0,
    direction: Direction = Direction.LEFT_TO_RIGHT,
) -> dict[str, Point]:
    """Pixel position of every key: the source of an edge outside a cycle in a layer
    before its target. The same graph always gives the same positions."""
    nodes = sorted(set(keys))
    known = set(nodes)
    out: dict[str, set[str]] = defaultdict(set)
    for source, target in links:
        if source in known and target in known and source != target:
            out[source].add(target)
    neighbours: dict[str, set[str]] = defaultdict(set)
    for source, targets in out.items():
        for target in targets:
            neighbours[source].add(target)
            neighbours[target].add(source)
    components = _components(nodes, neighbours)
    linked = sorted(
        (component for component in components if len(component) > 1),
        key=lambda component: (-len(component), component[0]),
    )
    loose = sorted(component[0] for component in components if len(component) == 1)
    layer_gap = LAYER_GAP[direction] * scale
    node_gap = NODE_GAP[direction] * scale
    gap = COMPONENT_GAP * scale
    # (along, across): along the direction, across it.
    placed: dict[str, tuple[float, float]] = {}
    cursor = 0.0
    for component in linked:
        layers = _ordered_layers(component, _acyclic(component, out))
        width = (max(len(layer) for layer in layers) - 1) * node_gap
        middle = cursor + width / 2
        for depth, layer in enumerate(layers):
            for index, key in enumerate(layer):
                placed[key] = (
                    depth * layer_gap,
                    middle + (index - (len(layer) - 1) / 2) * node_gap,
                )
        cursor += width + gap
    positions = {
        key: Point(along, across) if direction is Direction.LEFT_TO_RIGHT else Point(across, along)
        for key, (along, across) in placed.items()
    }
    top = max((point.y for point in positions.values()), default=-gap) + gap
    left = min((point.x for point in positions.values()), default=0.0)
    for index, key in enumerate(loose):
        row, column = divmod(index, LOOSE_PER_ROW)
        positions[key] = Point(left + column * LOOSE_X_GAP * scale, top + row * LOOSE_Y_GAP * scale)
    return positions


def _components(nodes: list[str], neighbours: dict[str, set[str]]) -> list[list[str]]:
    """Connected components, each sorted, edges taken both ways."""
    seen: set[str] = set()
    components: list[list[str]] = []
    for start in nodes:
        if start in seen:
            continue
        seen.add(start)
        stack, component = [start], []
        while stack:
            key = stack.pop()
            component.append(key)
            for other in neighbours[key] - seen:
                seen.add(other)
                stack.append(other)
        components.append(sorted(component))
    return components


def _acyclic(component: list[str], out: dict[str, set[str]]) -> dict[str, set[str]]:
    """The component's edges, the ones closing a cycle reversed (depth-first walk in key
    order: an edge to a node still on the walk's path closes a cycle)."""
    edges: dict[str, set[str]] = defaultdict(set)
    state: dict[str, int] = {}  # 1: on the path, 2: done
    for root in component:
        if root in state:
            continue
        state[root] = 1
        path: list[tuple[str, list[str]]] = [(root, sorted(out[root]))]
        while path:
            key, todo = path[-1]
            if not todo:
                state[key] = 2
                path.pop()
                continue
            target = todo.pop(0)
            if state.get(target) == 1:
                edges[target].add(key)  # closes a cycle: reversed
                continue
            edges[key].add(target)
            if target not in state:
                state[target] = 1
                path.append((target, sorted(out[target])))
    return edges


def _ordered_layers(component: list[str], edges: dict[str, set[str]]) -> list[list[str]]:
    """Layers by longest path from the nodes nothing points to, each ordered by the
    mean index of its neighbours in the layer before (going down) or after (going
    up); a node with no such neighbour keeps its index, ties keep the current order.
    The last sweep goes down, so children sit next to their parent."""
    incoming: dict[str, set[str]] = defaultdict(set)
    for source, targets in edges.items():
        for target in targets:
            incoming[target].add(source)
    layer_of: dict[str, int] = {}
    remaining = {key: len(incoming[key]) for key in component}
    ready = sorted(key for key in component if not remaining[key])
    while ready:
        key = ready.pop(0)
        layer_of[key] = max((layer_of[source] + 1 for source in incoming[key]), default=0)
        for target in sorted(edges[key]):
            remaining[target] -= 1
            if not remaining[target]:
                ready.append(target)
        ready.sort()
    layers: list[list[str]] = [[] for _ in range(max(layer_of.values()) + 1)]
    for key in component:
        layers[layer_of[key]].append(key)

    def reorder(layer: list[str], reference: list[str], linked: dict[str, set[str]]) -> list[str]:
        index = {key: i for i, key in enumerate(reference)}

        def barycentre(position: int, key: str) -> float:
            near = [index[other] for other in linked[key] if other in index]
            return sum(near) / len(near) if near else float(position)

        ranked = sorted(enumerate(layer), key=lambda item: (barycentre(*item), item[0]))
        return [key for _, key in ranked]

    def down() -> None:
        for depth in range(1, len(layers)):
            layers[depth] = reorder(layers[depth], layers[depth - 1], incoming)

    for _ in range(SWEEPS):
        down()
        for depth in range(len(layers) - 2, -1, -1):
            layers[depth] = reorder(layers[depth], layers[depth + 1], edges)
    down()  # last: each layer follows the one it reads from
    return layers
