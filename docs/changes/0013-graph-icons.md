# Change: icons for the graph nodes

Status: done

## Goal
On the Graph page every node is a plain coloured dot: telling a `lot` from a
`criterion`, or a `server` from a `component`, means reading the legend. Draw each
node as an icon that says what it is, keeping the colour per type, and let each
profile choose the icons of its entity types.

## Scope
### Icon catalogue (infrastructure)
- A fixed catalogue of icons, name -> SVG path (view box `0 -960 960 960`), taken from Google's
  Material Symbols (Apache 2.0) and copied into the code base: no download at run
  time, no CDN. Names are the Material ones (`gavel`, `description`, `dns`...).
- About 40 icons, enough for the three current profiles plus generic ones
  (`category`, `label`, `folder`...). Adding an icon later is a code change.
- The licence and the origin of the paths are written at the top of the catalogue
  file.

### Profile format
- An entity type takes an optional `icon` key: the name of an icon of the
  catalogue.
- At load, an unknown name is refused like any other profile error, with its dotted
  path (`entity_types.lot.icon: unknown icon 'gavell'`).
- `profile_read` returns the `icon` of each entity type that has one (it is part of
  the profile; MCP clients may ignore it).
- `tender`, `architecture` and `code_python` give an icon to every entity type. Each
  profile's `version` grows by one (tender 5, architecture 3, code_python 2), as
  profiles.md requires for any change; the "only adds" tests keep a copy of the
  previous version of each.

### Graph drawing (Graph page)
- Each node is a disc of its type's colour with the icon drawn in white inside
  (an SVG data URI as the ECharts `symbol`). Entities keep the larger size,
  `Alert`, `Fragment` and `Document` the smaller one.
- Colours: a fixed palette, assigned to the types in the order of the legend, so the
  disc and the legend entry always match.
- An entity type with no `icon` gets the generic icon `category`.
- `Alert`, `Fragment` and `Document` have fixed icons (`warning`, `notes`,
  `description`), whatever the profile.
- The legend shows the same disc and icon as the nodes.
- The project's profile gives the icons; a type in the graph that the loaded profile
  does not know (project bound to an older version) gets `category`.
- Captions, hover, selection, filters and the 300-node limit are unchanged.

### Not in scope
- Icons elsewhere (Review page, Facts page, profile page, node panel).
- Choosing colours in the profile.

## Acceptance criteria
1. A profile with `icon: gavel` on an entity type loads, and `profile_read` returns
   that icon for the type.
2. A profile with an icon name missing from the catalogue is refused at startup with
   `entity_types.<type>.icon: unknown icon '<name>'`.
3. Every entity type of `tender`, `architecture` and `code_python` has an icon, and
   each new version only adds to the previous one.
4. In the chart options, every node has an image symbol holding its type's icon and
   its type's colour; two nodes of the same type have the same symbol.
5. An entity type with no icon is drawn with `category`; `Alert`, `Fragment` and
   `Document` with `warning`, `notes` and `description`.
6. Each legend entry uses the same symbol as the nodes of its type.
7. Entities are drawn larger than alerts, fragments and documents.

## Docs
- profiles.md: the `icon` key, its check at load, the new versions.
- mcp.md: `icon` in the `profile_read` response.
- ui.md: Graph page, View: icon in a coloured disc instead of one colour per type.
- ADR 0014: icons as vendored Material Symbols SVG paths named in the profile
  (why not an icon font or a CDN: ECharts draws symbols from a path or an image, and
  the app stays offline).
