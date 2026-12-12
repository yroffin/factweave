# Spec: Projects

A project is an isolated workspace: the documents of one analysis (for example one
public tender) and everything derived from them. There is one instance of the data
per project (ADR 0001); nothing is shared between projects.

## Storage
- All projects live under the folder `PROJECTS_DIR`.
- A project is a sub-folder `PROJECTS_DIR/<name>/`. Its name is the folder name.
- A project folder contains:
  - `files/`: the original files of its documents;
  - `db.sqlite`: its documents and fragments, created on the first upload
    (see documents.md).
- `core` is the only service that writes to `PROJECTS_DIR`.

## Project name
- Contains only lowercase letters (`a-z`), digits (`0-9`) and `-`.
- Is not empty.
- Is unique within `PROJECTS_DIR`.

## List projects
- Returns the names of the sub-folders of `PROJECTS_DIR`, sorted alphabetically.
- Files directly under `PROJECTS_DIR` (not folders) are ignored.
- Sub-folders whose name is not a valid project name (e.g. `Notes`, `.cache`) are
  ignored.
- If `PROJECTS_DIR` does not exist, it is created and the list is empty.

## Create a project
- Input: a name.
- If the name breaks the format rule, the project is refused with an invalid-name
  error and nothing is written.
- If a project with that name already exists, the project is refused with an
  already-exists error and nothing is written.
- Otherwise, creates `PROJECTS_DIR/<name>/files/`. The project then appears in the
  list.

## Configuration
- `PROJECTS_DIR` (default `./projects`): see configuration.md.
