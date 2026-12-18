# Spec: Checks and alerts

Deterministic checks compare the stored facts and relations of a project, across
entities, without asking an AI (ADR 0001): same data, same alerts. They raise what a
single attribute cannot show, such as a mission element already done in one place and
remunerated in another. Checks read facts and relations and write only alerts.

## Checks of a profile
- The checks are listed in the profile (`checks`: id, severity, description; see
  profiles.md).
- Each implementation in `core` declares the profiles it serves. Implementations are
  found by profile and check id: a check of a profile runs the implementation of that
  id declared for that profile, or else the generic implementation of that id, which
  serves every profile. Two profiles may so reuse a check id with different rules;
  one never runs the code of another's.
- In `core`, `conflicting_values` is generic; `endpoint_without_handler` and
  `duplicate_route` serve `code_python`; the 10 checks of the architecture table
  below serve `architecture`; every other implemented check serves `tender` only.
- A check of a profile with no implementation for it is logged once per profile when
  `core` starts, as a warning (`Check tender.unresolved_reference has no
  implementation: checks_run skips it`), and never run; the run lists it as skipped.
  An implementation with no check in the profile is never run.
- A run uses the profile the project is bound to (facts.md, Profile of a project). A
  project bound to no profile runs nothing. When its profile is no longer loaded, the
  run fails with `Profile <name> not found`.

## What counts
- Only facts and relations that are not `rejected` count, of entities that are not
  `rejected`; a relation counts only when its source and its target count.
- A `validated` fact counts like a `proposed` one; the alert says how many of its facts
  are still `proposed`.
- Where a check needs one number from an attribute (a weight, points) and the
  attribute's facts give several, that entity or group is skipped: `conflicting_values`
  reports it.

## Implemented checks
Sources in messages are `<file name> p. <pages>`, `<file name> <path>:<line start>-<line end>`
for a fragment of a code archive, `<file name> #<fragment id>` for another fragment
without pages; several sources are joined by `, `. Numbers are written
without a useless decimal part (`40`, `12.5`). The severity is the profile's unless
the rule says otherwise. Below, `<…>` stands for the data.

| Check | Rule | Message |
|-------|------|---------|
| `weights_sum_to_100` | Top-level criteria (not the source of a `SUB_CRITERION_OF`) are grouped by the source of their `HAS_CRITERION` (the consultation or a lot; criteria without one form one group). The weights of a group, when at least one criterion has one, sum to 100 (± 0.01). | `Criteria of <owner label>: weights sum to <sum> %, not 100 %: <label> <weight> % (<sources>), …` (`the consultation` for criteria without owner) |
| `subcriteria_match_parent` | For each criterion with sub-criteria (`SUB_CRITERION_OF` targets it): the sub-criteria weights sum to the parent weight, their points to the parent points (± 0.01). When the parent has only a weight and the sub-criteria only points (or the reverse), an **info** alert gives both sums, whatever they are. | `Criterion <label>: sub-criteria sum to <sum> % (<sources>), parent is <weight> % (<sources>)` (or `points`); info: `Criterion <label>: units differ, parent in % (<weight>, <sources>), sub-criteria in points summing to <sum> (<sources>)` |
| `conflicting_values` | An attribute of an entity, not marked `many`, has several values. Values compare as in facts.md (Grouping by attribute), except that `string` and `text` values ignore case, accents and surrounding spaces (`Mairie de Vigy` and `mairie de vigy ` agree). | `<entity label> (<type>), <attribute>: <value> <unit> (<sources>) vs <value> <unit> (<sources>)` |
| `mission_scope_consistent` | `mission_element` entities are grouped by `code`. Within a code: (1) one attribute among `included`, `already_done`, `remunerated`, `optional` is `true` in one entity and `false` in another; (2) `already_done: true` and `remunerated: true` are both stated, by one entity or two; (3) `included: false` and `optional: true` are both stated. One alert per code and rule. | `Mission <code>: <yes word> (<sources>) but <no word> (<sources>)` with the words included / excluded, already done / not done yet, remunerated / not remunerated, optional / not optional; `Mission PRO: already done (<sources>) but remunerated (<sources>)`; `Mission OPC: excluded (<sources>) but optional (<sources>)` |
| `single_source` | With 2 imported documents or more: the consultation `reference`, the consultation `procedure` and the submission deadline (`at` and `date` of the milestones of kind `submission_deadline`, their `kind` facts when they have no date) are each cited from one document only. Nothing is raised for an item with no fact. | `Consultation <reference \| submission deadline \| procedure> cited from <file name> only, out of <n> imported documents` |
| `cited_document_missing_from_dce` | A `dce_document` is the target of a `REFERS_TO` and of no `INCLUDES`. The alert cites the document's facts and names the referring entities. | `Document <label> (<sources>) is referred to by <labels> but not listed in the DCE` |
| `deadline_order` | Each date (`at` or `date`) of a milestone of kind `questions_deadline` is before each date of a milestone of kind `submission_deadline`. Two times compare as times; a date against a time compares days (same day: no alert); two dates must differ. | `Questions deadline <value> (<source>) is not before the submission deadline <value> (<source>)` |
| `tax_basis_mismatch` | A price criterion is a criterion whose label (entity label, `label` or `scoring_formula`, value or raw text) contains the word `prix` or `price` (case and accents ignored). When one of its `label` or `scoring_formula` facts states `HT` or `TTC` (as a word) and an `estimated_amount` of the consultation or of a lot has unit `HT` or `TTC` not among them, one alert per such pair. | `Estimated amount <value> <unit> (<source>) but price criterion <label> in <HT \| TTC> (<source>)` |
| `endpoint_without_handler` | An `endpoint` is the source of no `HANDLED_BY`. The alert cites its `method` and `route` facts (all its facts when it has neither). | `Endpoint <method> <route> has no handler (<sources>)` (the entity label when it has no method or route) |
| `duplicate_route` | `endpoint` entities with a `method` and a `route` are grouped by their first method and route value, compared as stored. A group of 2 endpoints or more raises one alert citing their method and route facts. | `Route <method> <route> is declared by <n> endpoints: <sources>` |
| `reference_varies` | The `reference` facts of the consultation entities give more than one value, compared as stored (case and inner spaces count). | `Consultation reference varies: <value> (<sources>), <value> (<sources>)` |

Not implemented for `tender` (logged at startup): `required_document_without_listing`
and `unresolved_reference`. Every check of `architecture` and of `code_python` is
implemented.

### Checks of `architecture`
Shared rules:
- **Documents of an entity**: the imported documents its facts cite.
- **Kind of an imported document**: the `kind` facts of the `source_document` entities
  whose facts cite that document (`DAT`, `CMDB_EXTRACT`, `FLOW_MATRIX`, `MINUTES`,
  `SLA`). A document may have no kind; checks that need one then ignore it. A server
  or flow is *described in a DAT* when one of its facts cites a document of kind `DAT`
  (same for the other kinds).
- **Date of an imported document**: the `date` facts of those same `source_document`
  entities; none, or several different dates, means no date.
- **Hostname**: the `hostname` value folded (lower case, no accents, trimmed). Servers
  with the same hostname are the same machine, whatever the document. Messages write
  the hostname as the first server of the group states it.
- **Environment of a server**: the targets of its `IN_ENVIRONMENT`; without one, every
  `environment` entity whose `kind` or `name` equals its `environment` value (folded).
- **Values** compare as in `conflicting_values`, except that durations compare in
  minutes (minutes, hours, days, weeks: `4 hours` and `240 minutes` agree); `months`
  and `years` compare only with the same unit. Percents are written `99.95 %`.
- **Name of a flow**: its first `flow_id`, else its first `description`, else its
  label.
- Every alert cites the facts that produce it and names their entities.

| Check | Rule | Message |
|-------|------|---------|
| `server_attribute_mismatch` | Servers grouped by hostname, whose facts cite 2 documents or more. For each of `ip`, `ram_gb`, `vcpu`, `os`, `os_version`, `zone`, `environment`, `status`: the facts of the group give more than one value. One alert per hostname and attribute, citing the attribute's facts. | `Server <hostname>, <attribute>: <value> (<sources>) vs <value> (<sources>)` |
| `server_missing_from_inventory` | Only when the project has a `DAT` document and a `CMDB_EXTRACT` document. A hostname described in a DAT and in no CMDB extract, or the reverse. One alert per hostname, citing its `hostname` facts in those documents. | `Server <hostname> is in <DAT files> (<sources>) but in no CMDB extract` (or `is in <CMDB files> (<sources>) but in no DAT`) |
| `stated_count_mismatch` | Each `server_count` fact N of an environment, in document D: the distinct hostnames of the servers described in D whose environment is that one count M >= 1 and M != N. Nothing when D describes none of its servers. Cites the count and the hostname facts in D. | `Environment <name> states <N> servers (<source>) but <D> describes <M>: <hostnames, sorted>` |
| `ip_outside_environment_range` | A server `ip` that is in none of the `network_range` (CIDR) of its environments. An invalid ip or CIDR is skipped (Python `ipaddress`); a server whose environments give no valid range is skipped. | `Server <hostname> has ip <ip> (<source>), outside <environment> <range> (<sources>)` (several ranges joined by ` or `) |
| `flow_breaks_zone_rule` | A flow with a `source_zone` and a `target_zone` (its first of each, different once folded); a `network_zone` whose `name` equals the source zone (folded) has an `allowed_targets` list, and the target zone is not in it (folded). One alert per flow and distinct list. | `Flow <name> goes from <zone> to <zone> (<sources>); <zone name> may only reach <targets> (<sources>)` |
| `unencrypted_flow` | A flow with an `encrypted` fact false, unless every one of its `status` values is `planned` or `closed` (no status counts as active). | `Flow <name> is not encrypted (<sources>)` |
| `flow_without_matrix_entry` | Only when the project has a `FLOW_MATRIX` document. A flow described in a DAT and not in a flow matrix matches a matrix flow when `SAME_FLOW_AS` links them (either direction), or when they share a `port` and a target (hostname of a `CONNECTS_TO` server, or `target_name`, folded); a DAT flow with a port and no target matches any matrix flow with that port. A DAT flow matching none raises an alert citing its `description`, `target_name` and `port` facts. | `Flow <description> (<targets>:<ports>, <sources>) has no entry in the flow matrix` (the part missing left out) |
| `service_level_mismatch` | Service levels are grouped by `SAME_SERVICE_LEVEL_AS` (both directions, transitive), and, for each `kind`, all of them when every document having that kind has exactly one service level of it (full and log backups in one DAT so stay apart unless linked). A group of 2 or more whose `percent_value` or `duration_value` facts give more than one value raises one alert per attribute. | `Service level <kind>: <value> (<sources>) vs <value> (<sources>)` |
| `decommissioned_still_in_service` | A decision with `action` decommission, an effective date (the one date of its `due_date` facts, else of its `decided_on` facts) and a `CONCERNS_SERVER` server of hostname H. A server of hostname H with `status` in_service, or a flow with a `CONNECTS_FROM` / `CONNECTS_TO` server of hostname H and `status` active, whose status fact cites a document dated after the effective date. One alert per decision and server or flow (its first such status fact). | `Decision <code> decommissions <H> on <date> (<sources>), but <document> of <date> still shows it in service (<source>)` (or `still shows flow <name> active`) |
| `end_of_life_os` | Each `os` fact, joined with each `os_version` fact of the server (alone when it has none), folded, matches an entry of the end-of-life table whose end date is on or before the date of the document of the `os` fact (the run date when it has none). | `Server <hostname> runs <os> <version>, end of life since <date> (<sources>)` |

End-of-life table, in code (`_END_OF_LIFE_OS`; dates from endoflife.date): CentOS
Linux 7 2024-06-30, CentOS Linux 8 2021-12-31, CentOS Stream 8 2024-05-31, RHEL 6
2020-11-30, RHEL 7 2024-06-30, Windows Server 2008 / 2008 R2 2020-01-14, Windows
Server 2012 / 2012 R2 2023-10-10, Debian 9 2022-06-30, Debian 10 2024-06-30, Debian 11
2026-08-31, Ubuntu 16.04 2021-04-30, Ubuntu 18.04 2023-05-31, Ubuntu 20.04 2025-05-31.
`CentOS 7.9` and `CentOS Linux 7` both match CentOS Linux 7; `RHEL` may be written
`Red Hat Enterprise Linux`. Adding an OS is a code change.

## Alerts
An alert has: its check id, its severity, its message, the facts that produce it (at
least one: their fragments are its sources), the entities involved (those of its facts,
plus the owner of the criteria, or the entities referring to a document), when a run
first raised it, and, once dismissed, `dismissed_at` and `dismiss_note`.

- **Key**: an alert is known by its check id and the set of its fact ids.
- **A run** of the checks makes the alerts of the checks it ran the ones found, in one
  transaction; alerts of other checks are left alone:
  - a key found again keeps its alert (id, date, dismissal), with the new message,
    severity and entities;
  - a key not found again is deleted, dismissed or not;
  - a new key is stored open.
  So a dismissed alert stays dismissed while the same facts produce it, and an alert
  comes back open when a new fact changes its facts. Rejecting one of two conflicting
  facts closes the alert at the next run. Two runs on the same data give the same
  alerts (same ids).
- One run never stores two alerts with the same key: the first one found is kept.
- **Listing**: most severe first (error, warning, info), then by id. Filters:
  `severity`, `check_id`, and dismissed alerts are left out unless asked for. Paginated
  like facts (`limit` 1 to 50, default 20). Each alert gives its facts as they are now:
  entity, attribute, fragment, document, status; and how many are `proposed`.
- **Counts**: open alerts by severity, and the number of dismissed alerts.
- **Dismiss and undo** happen in the UI only. Dismissing a dismissed alert fails with
  `Alert <id> is already dismissed`, undoing an open one with `Alert <id> is not
  dismissed: nothing to undo`, an unknown id with `Alert <id> not found`. The note is
  trimmed; undo clears it.
- A run and the reviews of a project never interleave (the project lock).

## Storage
Schema version 8 adds the table `alert` to `projects/<name>/db.sqlite` (ADR 0004):

| Column         | Content                                                  |
|----------------|----------------------------------------------------------|
| `id`           | Never given again                                        |
| `check_id`     | Check id of the profile                                  |
| `severity`     | `info`, `warning` or `error`                             |
| `message`      | Built from the data, in English                          |
| `fact_ids`     | Sorted JSON array of fact ids; unique with `check_id`    |
| `entity_ids`   | Sorted JSON array of entity ids                          |
| `created_at`   | When a run first raised it                               |
| `dismissed_at` | When a person dismissed it; `NULL` while open            |
| `dismiss_note` | The person's note                                        |
