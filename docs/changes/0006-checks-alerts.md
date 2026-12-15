# Change: Deterministic checks (`checks_run`) and Alerts page, profile v4

Status: ready (after the Facts page)

## Goal
The third Vigy run stored one mission_element per code and per document, as asked.
The contradictions are now in the data (PRO already done but remunerated, OPC
excluded / optional, OPC from APD or from PRO) but `facts_list` shows a single
conflict, because they sit across entities, not inside one attribute. Only checks
that compare entities can raise them, without asking the AI again. Checks are
deterministic code: same data, same alerts.

## Scope
### Profile v4 (`profiles/tender.yaml`, provided)
- `mission_code` gains `AMT` and `EP` (AMT was written as OTHER).
- Method: canonical names for organisations, wording in `raw_text` (the only
  conflict found was "Mairie / Ville / commune de Vigy"); read `facts_list` before
  writing.
- Version 4 only adds: projects bound to v3 move to v4 on the next write.

### Checks
- Each check id of the profile maps to one check implementation in infrastructure
  (SQL over the project database, plus Python where SQL is awkward). A profile check
  with no implementation is reported once at startup as a warning in the log and
  skipped; an implementation with no profile entry is never run.
- Only facts and relations not `rejected` count. A validated fact counts like a
  proposed one, but the alert says how many of its facts are still proposed.
- Implemented checks (tender):
  - `weights_sum_to_100`: top-level criteria weights of the consultation (or of
    each lot) sum to 100;
  - `subcriteria_match_parent`: same unit rule as in the profile description;
  - `conflicting_values`: attributes with several distinct values (comparison
    ignores case, accents and surrounding spaces for string and text);
  - `mission_scope_consistent`: for each mission code, the mission_element entities
    disagree on included / already_done / remunerated / optional, or one is
    `already_done: true` and another `remunerated: true`;
  - `single_source`: reference, submission deadline or procedure cited from one
    document while several are imported;
  - `cited_document_missing_from_dce`, `deadline_order`, `tax_basis_mismatch`,
    `reference_varies`: as described in the profile;
  - `required_document_without_listing` and `unresolved_reference`: skipped for now
    (need a definition of "listed"; logged as not implemented).
- An alert: check id, severity (from the profile), message in English built from the
  data (`Mission PRO: already done (CCAP p.3) but remunerated (CCAP p.4)`), the facts
  and entities involved (their fragments give the sources).
- A run of the checks replaces the open alerts of the checks it ran; alerts the user
  dismissed stay dismissed as long as the same facts produce them (same check, same
  fact ids).
- Storage: table `alert` (migration), with `dismissed_at`, `dismiss_note`.

### MCP
- `checks_run(project)`: runs every implemented check, returns the counts per
  severity and the alerts (paginated like `facts_list`). Writes only alerts, never
  facts. Annotations: not read-only, idempotent.
- `alerts_list(project, severity?, check_id?, include_dismissed=false, offset, limit)`.
- The AI client can turn an alert into an `issue` with `facts_propose` if it judges
  it real; dismissing an alert is UI only.

### UI
- Button "Run checks" on the Facts page and a page "Alerts": grouped by severity,
  each alert with its message, its sources (same side panel as the Facts page) and
  a link to the facts involved; dismiss with a note, undo.
- The Facts page shows a badge on entities that have open alerts.

## Acceptance criteria
1. On the Vigy project, `checks_run` raises `mission_scope_consistent` for PRO
   (already done vs remunerated) and for OPC (excluded vs optional), each alert
   citing both fragments.
2. `weights_sum_to_100` raises nothing on Vigy (40 + 60); a test project with
   40 + 50 raises one error.
3. `subcriteria_match_parent` on Vigy raises one info alert: parent in %, children in
   points, sums 40 and 40.
4. "Mairie de Vigy" vs "mairie de vigy " is not a conflict; 12 months vs 10 months
   on the same attribute is.
5. Rejecting one of two conflicting facts in the UI, then running the checks, closes
   the alert.
6. A dismissed alert stays dismissed after a new run with the same facts, and comes
   back if a new conflicting fact is added.
7. Running the checks twice in a row gives the same alerts (idempotent).
8. Loading tender v4 gives 17 entity types, 19 relation types, 11 checks, 13 method
   rules; `mission_element.code = "AMT"` is accepted.
9. `ruff check`, `ruff format --check`, `mypy`, `lint-imports` and `pytest` pass.

## Specs to create or update
- docs/specs/checks.md (new: each check, its rule and message)
- docs/specs/ui.md (Alerts page, badge, Run checks)
- docs/specs/mcp.md (`checks_run`, `alerts_list`)
- docs/specs/profiles.md (v4)
