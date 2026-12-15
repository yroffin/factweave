# ADR 0012: Profile chosen per project, checks per profile

Status: accepted (2026-12-16)

Amends ADR 0009 on one point: "`core` holds one implementation per check id".

## Context
`core` loads several profiles (`tender`, then `architecture` for IT architecture
files). Until now a project was bound to whatever profile the MCP client named in its
first `facts_propose`, the UI never showed it, and check implementations were found by
check id alone: a second profile reusing an id (`single_source`, `conflicting_values`)
would have run code written for tender entities. Profiles were also copied into the
Docker image, so adding one meant a rebuild.

## Decision
- A person chooses the profile of a project in the UI, when creating it. Creating a
  project creates its database and stores the binding (`project_profile`) at once.
  The profile may change only while the project has no entity; after that, its facts
  are tied to the profile's entity types.
- Projects created earlier and never written to have no binding: they choose a profile
  on their page, and `facts_propose` still binds them on their first write when it
  names a profile. Otherwise `facts_propose` uses the project's profile and its
  `profile` argument is optional: the client no longer decides the domain of a
  project.
- Each check implementation declares the profiles it serves, or none for a generic
  check that serves every profile. Implementations are found by (profile, check id),
  then by check id among the generic ones. `conflicting_values` is generic; the other
  checks serve `tender`. `checks_run` reports the checks of the profile it skipped
  for lack of an implementation.
- docker compose mounts `./profiles` read-only on `/app/profiles`. The image keeps its
  copy for runs without the mount.

## Consequences
- A new domain needs a profile file and a restart; its checks run as soon as an
  implementation declares that profile. Until then they are listed as not
  implemented (startup log, profile page, `checks_run`'s `skipped`).
- Two profiles may give one check id different rules without clashing.
- `projects_list` returns objects (`name`, `profile`, `profile_version`) instead of
  names: MCP clients reading plain strings must adapt.
- Rejected alternatives: a profile per document (a project's facts and checks would
  mix vocabularies); binding by the client's first write only (the AI client would
  choose the domain, and nothing would show it).
