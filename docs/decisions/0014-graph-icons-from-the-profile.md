# ADR 0014: Graph icons named in the profile, drawn from vendored Material Symbols

Status: accepted (2026-12-18)

## Context
On the Graph page every node was a plain coloured dot. With 10 to 17 entity types per
profile, telling a `lot` from a `criterion`, or a `server` from a `component`, meant
reading the legend. Each node should show what it is, through an icon. Three questions
follow: who chooses the icon of a type, where the icons come from, and how ECharts
draws them.

## Decision
- The profile chooses: an entity type takes an optional `icon` key, the name of an
  icon. Entity types belong to profiles, so a new profile brings its icons without a
  code change. An unknown name stops `core` at startup like any other profile error.
- The icons are a fixed catalogue of Google's Material Symbols (Outlined, weight 400,
  Apache 2.0), copied into `factweave/infrastructure/icons.py`: name -> the `d` of the
  icon's single SVG path, in the view box `0 -960 960 960`. Names are the Material
  ones, so a profile author can pick an icon from the Material catalogue. Adding an
  icon is copying its path into that file.
- ECharts draws a node from its `symbol`: a built-in shape, a `path://` or an
  `image://`. Each category's symbol is an SVG data URI (`image://data:image/svg+xml;
  base64,...`): a disc of the category's colour with the icon in white inside. The
  legend shows the same symbol.
- `Alert`, `Fragment` and `Document` are not entity types: their icons are fixed in
  the Graph page. A type with no icon gets `category`.
- The icon is display only: a new version of a profile may add, change or drop one,
  unlike its attributes (profiles.md, Versions). Like any change of the file, it still
  takes a new version number.

## Consequences
- The page stays offline: no icon font or CDN to load, no file served for the icons.
- The catalogue is small (45 icons). A profile needing another icon needs a code
  change first.
- `profile_read` returns the icon of each type that names one; MCP clients may ignore
  it.
- Colours are not chosen in the profile: a fixed palette of 12 is given to the
  categories in legend order and cycles past the last one, so two categories of a big
  graph may share a colour but not an icon.
- Rejected alternatives: the Material Icons font NiceGUI already serves (ECharts
  draws on a canvas and cannot use a font glyph as a symbol); `path://` symbols (one
  colour only: no disc behind the icon, and a thin glyph is hard to click); a fixed
  map type -> icon in the Graph page (each new profile would need a code change);
  downloading the icons at run time (the app must work offline).
