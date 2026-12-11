# Spec: Configuration

`core` reads its settings from environment variables only (ADR 0003). A `.env` file
in the working directory is read too, for local runs; `.env.example` lists every
variable.

## Variables
| Variable       | Default                 | Meaning                                    |
|----------------|-------------------------|--------------------------------------------|
| `PROJECTS_DIR` | `./projects`            | Folder holding one sub-folder per project. A relative path is resolved from the working directory. |
| `INGEST_URL`   | `http://localhost:5001` | Base URL of the docling-serve `ingest` service. |

- A variable with a default may be left unset: `core` starts with the default.
- docker compose sets both variables for the container (`/data/projects` and
  `http://ingest:5001`).
- A variable without a default is required: when it is missing, `core` stops at
  startup with a message naming it. No default ever holds a secret.
