# CGPT Bridge v1.0 Core Release Design

## Goal

Release a stable, public, cross-platform local bridge for Custom GPT Actions. It must safely operate on projects explicitly registered by the user, without Godot integration, desktop control, screenshots, or any other UI automation.

## Public API

The OpenAPI document exposes exactly six Actions:

| Action | Supported operations |
| --- | --- |
| `bridgeRead` | `projects`, `tree`, `read`, `search`, `metadata` |
| `bridgeEdit` | `create`, `write`, `replace`, `patch`, `delete` |
| `bridgeAsset` | `create_binary`, `write_binary`, `import`, `metadata`, `image_inspect`, `validate` |
| `bridgeValidate` | `run` |
| `bridgeGit` | `status`, `diff`, `branches`, `log`, `worktrees`, `stage`, `commit` |
| `bridgeAdmin` | `status`, `audit`, `backups`, `consent` |

No `bridgeVisual` action is included. Every operation above has a tested implementation; no schema endpoint is a placeholder.

## Configuration

Users run `cgpt-bridge init` and explicitly add project roots. Each project may define named validation commands, a write-allowed asset directory list, and optional staging directories. The configuration stores absolute resolved paths only in the user's platform state directory and is excluded from Git.

Validation commands are lists of literal executable arguments. API requests may select a configured task but may not append command arguments or supply shell source.

## Files and assets

Text reads are UTF-8, paginated, and capped at 1 MiB/400 lines. Text writes are capped at 1 MiB, require local write consent, require `expected_sha256` for replacement, create a bridge-owned backup, and use atomic replacement.

Binary assets are allowed only below a project-configured asset directory. The API accepts base64 with a hard byte limit or imports an already-existing source file only from a configured staging directory. All binary writes require consent and SHA-256 on replacement. Deletes are moved into bridge-managed trash.

Image inspection supports PNG through standard-library parsing and returns MIME type, dimensions, alpha indication, size, and SHA-256. Other assets return generic metadata. Asset validation verifies size, extension, MIME signature where supported, and optional expected dimensions/alpha.

## Git

The Git adapter calls the local `git` executable with fixed argument lists. Status, diff, branches, log, and worktrees are read-only. Stage and commit require local write consent; commit accepts a bounded message and only user-supplied explicit paths already inside the selected repository. Branch switching, merging, deletion, stashing, remotes, fetch, push, and arbitrary Git arguments are outside v1.0.

## Admin and audit

`bridgeAdmin` returns only bridge status, consent state, recent audit entries, and bridge-owned backup metadata. Audit entries contain event metadata but never tokens, file contents, or base64 data.

## CLI and installation

The package supports Python 3.11+ with standard-library runtime dependencies. `pipx install cgpt-bridge` is the documented primary install path; local source installation is also supported. The CLI provides `init`, `add-project`, `start`, `schema --server-url`, `writes on|off`, and `doctor`.

The server binds to loopback only. Tunnels are optional and are neither bundled nor configured automatically. The README documents that a tunnel must preserve bearer-token authentication.

## Security and portability

All paths are lexically inspected and resolved inside selected project roots. Traversal, absolute API paths, symlinks, hidden repository metadata, known secret names, common key/certificate suffixes, and oversized files are rejected.

The v1.0 core has identical behavior on Windows, macOS, and Linux. CI runs the test suite on each platform and scans tracked files for runtime, configuration, and secret artifacts.

## Non-goals and extensions

Godot import/launch, image screenshots, mouse/keyboard control, image-generation import, external vision calls, and UI review are out of scope. Future packages may add them as optional adapters without changing the six core Action IDs.

## Release criteria

- All six Actions and their documented operations pass integration tests.
- Generated schema contains exactly six Actions and no user secret.
- Clean virtual-environment install exposes all documented CLI commands.
- Tests are green on current Windows; CI defines Windows, macOS, and Linux jobs.
- `git diff --check` passes and tracked-file hygiene checks find no configuration, token, runtime, backup, log, or screenshot artifact.
- README accurately lists v1.0 capabilities and explicit non-goals.
