# Spec: Configuration

`core` reads its settings from environment variables only (ADR 0003). A `.env` file
in the working directory is read too, for local runs; `.env.example` lists every
variable.

## Variables
| Variable       | Default                 | Meaning                                    |
|----------------|-------------------------|--------------------------------------------|
| `PROJECTS_DIR` | `./projects`            | Folder holding one sub-folder per project. A relative path is resolved from the working directory. |
| `PROFILES_DIR` | `./profiles`            | Folder holding the business profiles, `*.yaml` (see profiles.md). Must exist. A relative path is resolved from the working directory. |
| `INGEST_URL`   | `http://localhost:5001` | Base URL of the docling-serve `ingest` service. |
| `MAX_UPLOAD_MB` | `100`                  | Largest file accepted by an upload, in MB (1 MB = 1024 × 1024 bytes). Must be above 0. |
| `IMPORT_TIMEOUT_MIN` | `30`             | Longest time an import may take, queue wait included, in minutes (see documents.md, Time limit). Must be above 0. |

- A variable with a default may be left unset: `core` starts with the default.
- The Docker image sets `PROFILES_DIR` to `/app/profiles`, where it copies `profiles/`.
- docker compose mounts the host's `./profiles` read-only on `/app/profiles` for
  `core`, over the image's copy: adding or editing a profile needs a restart of `core`
  (`docker compose restart core`), not a rebuild. The copy serves runs without the
  mount.
- docker compose sets `PROJECTS_DIR` (`/data/projects`) and `INGEST_URL`
  (`http://ingest:5001`) for the container; `MAX_UPLOAD_MB` and `IMPORT_TIMEOUT_MIN` keep their default.
- A variable without a default is required: when it is missing, `core` stops at
  startup with a message naming it. No default ever holds a secret.
