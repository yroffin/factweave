# Spec: MCP server

`core` serves the Model Context Protocol so the user's MCP client (Claude Desktop,
Claude Code...) can read the projects. The AI runs in the client; `core` never calls a
model (ADR 0001). Every tool is read-only.

## Endpoint
- Streamable HTTP on `/mcp` of the `core` app: `http://localhost:9000/mcp` with docker
  compose. `/mcp/` answers too.
- Only requests with a localhost `Host` header (`localhost:<port>`, `127.0.0.1:<port>`,
  `[::1]:<port>`) are accepted; any other host gets HTTP 421.
- No authentication.
- Stateless (ADR 0005): no MCP session state; every tool but `projects_list`,
  `profiles_list` and `profile_read` names its project in a `project` argument.

## Errors
A failed call is an MCP tool error (`isError: true`) whose text is
`Error executing tool <tool>: <message>`. Messages:
- `Project <name> not found`: no project with that name, or an invalid name;
- `Document <id> not found`: no document with that id in the project;
- `Profile <name> not found`: no profile with that name;
- `limit: must be between 1 and 50, got <n>`, `offset: must be 0 or more, got <n>`.

## Tools
Each tool returns structured content; a list is returned as `{"result": [...]}`.

### `projects_list()`
The project names, sorted (see projects.md). `[]` when there is none.

### `documents_list(project)`
The documents of the project, in import order (see documents.md):

| Field            | Content                                              |
|------------------|------------------------------------------------------|
| `id`             | Document id, used by the other tools                 |
| `file_name`      | File name                                            |
| `status`         | `importing`, `imported` or `failed`                  |
| `fragment_count` | Number of fragments                                  |
| `page_count`     | Highest page number of its fragments; 0 without pages |
| `error`          | Why the import failed; `null` otherwise              |

`[]` when the project has no document. Listing never creates the project database.

### `document_outline(project, document_id)`
The headings of a document, one entry per distinct heading path, in order of first
appearance:

| Field            | Content                                                  |
|------------------|----------------------------------------------------------|
| `headings`       | Heading path, outermost first                            |
| `first_page`     | Smallest page of the first fragment under it; `null` without pages |
| `fragment_count` | Fragments with exactly this heading path                 |

Fragments without heading are left out. `[]` for a document without headings or not
imported.

### `fragments_read(project, document_id, page?, section?, offset?, limit?)`
The fragments of a document, in document order (see documents.md, Reading fragments).

| Argument  | Default | Meaning                                                    |
|-----------|---------|------------------------------------------------------------|
| `page`    | none    | Keep fragments on that page                                |
| `section` | none    | Keep fragments whose heading path contains this exact heading |
| `offset`  | `0`     | Skip that many matching fragments                          |
| `limit`   | `20`    | At most that many fragments, from 1 to 50                  |

Response:
- `fragments`: each with `fragment_id`, `position`, `headings`, `pages`, `text`,
  `truncated`;
- `total`: number of fragments matching the filters in the whole document;
- `next_offset`: the `offset` of the next read; `null` when the last matching fragment
  was returned.

Size cap: the texts of one response hold at most 100 000 characters. The response
stops before the fragment that would cross it, and `next_offset` points to that
fragment. A response always holds at least one fragment when one remains: a fragment
longer than 100 000 characters is returned alone, its text cut at 100 000 characters,
with `truncated: true`. The rest of a cut text cannot be read over MCP.

A document `importing` or `failed` has no fragment: `total` is 0.

### `profiles_list()`
The profiles (see profiles.md), sorted by name: each with `name` and `description`.

### `profile_read(name)`
One profile, to know what may be extracted:

| Field            | Content                                                        |
|------------------|----------------------------------------------------------------|
| `name`, `version`, `description` | As in the profile file                         |
| `vocabularies`   | Vocabulary name -> its values                                  |
| `entity_types`   | Each with `name`, `description` (`null` if none) and `attributes`: `name`, `type` (attribute type of profiles.md, `list_of_strings` for `list[string]`), `required`, `vocab` (`null` unless enum) |
| `relation_types` | Each with `name`, `sources` (list) and `target`                |
| `checks`         | Each with `id` and `description`                               |

Everything is in file order.
