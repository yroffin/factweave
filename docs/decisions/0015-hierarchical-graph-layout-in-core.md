# ADR 0015: Hierarchical layout of the graph computed in core

Status: accepted (2026-12-18)

## Context
The Graph page draws with ECharts (series `graph`), whose layouts are `force`,
`circular` and `none` (positions given by the caller). The force layout places nodes
where its simulation settles, so a consultation, its lots and their criteria, or an
endpoint, its function and its tables, end up anywhere. The person wants a layout
that reads along the relations, from left to right or from top to bottom. ECharts has
no hierarchical layout for a `graph` series: its `tree` series takes a tree, and the
graph of a project has cycles and nodes with several parents.

## Decision
- core computes the hierarchical positions, in pure Python, in
  `infrastructure/web/graph_layout.py`, and gives them to ECharts (`layout: "none"`,
  an `x` and `y` per node). It is a simple layered layout (Sugiyama-like):
  components laid out apart, cycles broken by reversing the edges a depth-first walk
  finds closing them, layers by longest path, order in a layer by the barycentre of
  the neighbours over a few sweeps, fixed gaps. No dummy nodes for edges skipping a
  layer, no edge routing.
- Everything is deterministic (key order, stable sorts): the same graph gives the
  same drawing.
- The series box is the size of the layout, so ECharts draws it at 1 px per unit,
  as it draws the force layout. Fitted to the chart, the `Spacing` setting would have
  no visible effect.
- The force layout gets fixed weights by edge kind, through the link `value` that
  ECharts maps to `force.edgeLength`. ECharts maps values relative to the ones
  present, so core sets the bounds of `edgeLength` from the weights present to keep
  each kind's length. The edge type, previously the link `value`, moves to the
  link's label.

## Consequences
- No new dependency, neither in Python nor served to the browser. The layout runs in
  the page's process on at most 300 nodes (MAX_VIEW_NODES), in a few milliseconds.
- Edges skipping layers are straight lines and may cross nodes; good enough for the
  graphs of a project, to revisit if it hurts.
- A big graph drawn hierarchically overflows the chart; the person zooms or pans,
  or lowers `Spacing`.
- Rejected alternatives: dagre or ELK in the browser (a JavaScript dependency to ship
  and wire into NiceGUI's ECharts element, for a result ECharts would still draw
  with `layout: "none"`); a Python layout library (a dependency for about a hundred
  lines); ECharts' `tree` series (needs a tree; ours has cycles and several parents);
  the `circular` layout (hard to read above about 50 nodes, and not asked for).
