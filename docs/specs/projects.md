# Spec: Projects

A project is an isolated workspace: the documents of one analysis (for example one
public tender) and everything derived from them. There is one instance of the data
per project (ADR 0001); nothing is shared between projects.

## Storage
- All projects live under the folder `PROJECTS_DIR`.
- A project is a sub-folder `PROJECTS_DIR/<name>/`. Its name is the folder name.
- A project folder contains:
  - `files/`: the original files of its documents;
  - `db.sqlite`: its profile binding, documents, fragments, facts and alerts, created
    with the project (a project created without profile gets it on its first upload,
    profile choice or write);
  - `graph.grafeo`: the graph projection of `db.sqlite`, created by the first graph
    read and rebuilt from it (see graph.md); never backed up.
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
- Input: a name and a profile (one of the loaded profiles, see profiles.md).
- If the name breaks the format rule, the project is refused with an invalid-name
  error and nothing is written.
- If a project with that name already exists, the project is refused with an
  already-exists error and nothing is written.
- If no profile has that name, the project is refused with `Profile <name> not found`
  and nothing is written.
- Otherwise, creates `PROJECTS_DIR/<name>/files/` and `db.sqlite`, and binds the
  project to the profile: its name and loaded version (facts.md, Profile of a
  project). The project then appears in the list.

## Profile of a project
- A project is bound to one profile, or to none when it was created before profiles
  were chosen at creation and has never been written to.
- A person may choose the profile of a project, or change it, while the project has
  no entity (whatever their status). The choice binds the project to the profile's
  name and loaded version.
- Once the project has an entity, the choice is refused with
  `Project <name> has <n> entities: its profile cannot change`.
- The choice holds the project lock, so no proposal adds an entity meanwhile.

## Delete a project
- Input: a project name. Offered in the UI only, never over MCP.
- Refused, and nothing changes, when there is no such project or the name is invalid
  (`Project <name> not found`), or when one of its documents is `importing`
  (`Project <name> has a document importing`). The check and the deletion hold the
  project's lock (see documents.md, Concurrent changes).
- Otherwise the project's open graph is closed, then the project folder (its
  `graph.grafeo` included) is renamed in one step to
  `PROJECTS_DIR/.deleted-<name>-<UTC timestamp>/`, then removed with all its content.
  From the rename on, the project is not listed and every use of it answers
  `Project <name> not found`.
- Deletion is for good: there is no trash and no undo.
- The name can be used again: a new project with it starts empty.

## Interrupted deletions
- A `.deleted-*` folder is never a project (not a valid name).
- At startup, `core` removes every `.deleted-*` folder left by a deletion that a stop
  or an error interrupted.

## Configuration
- `PROJECTS_DIR` (default `./projects`): see configuration.md.
