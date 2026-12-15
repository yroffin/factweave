# ADR 0009: Deterministic checks in core, alerts known by their facts

Status: accepted (2026-12-15)

## Context
Facts are stored one attribute value at a time, and `facts_list` only shows conflicts
inside one attribute of one entity. The contradictions of a tender file often sit
across entities: a mission element already done in the CCAP and remunerated a page
later, or excluded in the CCTP and optional in the CCAP. Only code that compares
entities can raise them, and `core` calls no model (ADR 0001). A person must also be
able to dismiss an alert once, without it coming back at every run.

## Decision
- The profile names the checks (id, severity, description); `core` holds one
  implementation per check id, in infrastructure. A check named by a profile with no
  implementation is logged at startup and skipped; an implementation no profile names
  never runs.
- A run reads the facts and relations that are not rejected from the project
  database in one SQL query each, then each check compares them in Python. That is
  simpler to read and test than one SQL query per rule, and a project holds at most a
  few thousand facts.
- Checks write only alerts, in a table `alert` of the project database (ADR 0004
  migration). An alert is known by its check id and the sorted set of its fact ids. A
  run replaces the alerts of the checks it ran: a key found again keeps its row (id
  and dismissal), a key not found again is deleted, a new key is stored open.
- `checks_run` is an MCP tool (not read-only, idempotent). Dismissing an alert is a
  UI action only, like fact review.

## Consequences
- Same facts, same alerts, same ids: a run can be repeated freely, by the client or
  the UI.
- A dismissal holds while the same facts produce the alert; a new fact or a rejected
  one changes the key, so the alert comes back open or is closed. The note of a
  dismissal whose alert closes is lost with it.
- Check messages are built in code, in English, from the data; changing a rule is a
  code change, not a profile change.
- Rejected alternatives: checks as SQL in the profile (a profile would carry code,
  and SQLite dialect into the YAML); identity by message (a reworded message would
  revive dismissed alerts); asking the AI client to compare (not deterministic).
