# CGPT Bridge

CGPT Bridge is a local, self-hosted safety boundary between a Custom GPT Action and directories you explicitly select. It exposes exactly six Actions (a Custom GPT can only register a small number of Actions), and each one internally dispatches dozens of named `operation` values — file access, binary assets, code execution/validation, refactoring, transactions, Git, and bridge administration. Cross-platform correctness (Windows/macOS/Linux) is a hard requirement, so there is no Godot or desktop UI automation of any kind — see [Non-goals](#non-goals).

## Safety model

- The server binds to `127.0.0.1` by default.
- Every project root is explicitly registered by you.
- Commands never go through a shell (`subprocess` is invoked with `shell=False`); an arbitrary executable can only run if you first add it to that project's `command_allowlist` in `config.json`.
- File edits, asset writes, transactions, Git branch/merge/stash/worktree mutations, `python_run`, `run_command`, `repeat_validation`, and the behavior-diff operations all require the local write toggle (`cgpt-bridge writes on`). Read-only operations — status/diff/log, named validation runs, `python_compile`, `discover_commands`, `dependency_inspect`, and the refactor "find" operations — work without it.
- Every Git branch- or HEAD-mutating operation accepts an optional `expected_branch` for optimistic-concurrency: the call fails if the repository has moved to a different branch since you last checked.
- Project traversal and common secret-bearing paths are rejected.
- The generated Action token stays in your local state directory and is never included in the schema.

## Install

Requires Python 3.11 or later and Git for Git operations.

```bash
pipx install cgpt-bridge
cgpt-bridge init
cgpt-bridge add-project my-project /absolute/path/to/project --asset-dir assets --staging-dir /absolute/path/to/staging
cgpt-bridge schema --server-url https://your-authenticated-tunnel.example > OPENAPI_READY.json
cgpt-bridge start
```

If you are working from a source checkout, use `python -m pip install .` instead. On Windows use an absolute path such as `C:\Projects\my-project`. Until the package is published on PyPI, install a public GitHub release with `pipx install git+https://github.com/<owner>/CGPT_bridge.git@v1.0.0`.

`cgpt-bridge doctor` verifies Git, registered project roots, and configured validation executables. Runtime state is outside the repository: `%LOCALAPPDATA%\CGPT Bridge` on Windows, `~/Library/Application Support/CGPT Bridge` on macOS, and `$XDG_STATE_HOME/CGPT Bridge` (or `~/.local/state/CGPT Bridge`) on Linux.

To use a separate state directory during testing, place `--state-dir` before the command, for example: `cgpt-bridge --state-dir C:\Temp\cgpt-bridge init`. Named validation tasks are configured as literal command arrays in the local `config.json`; [examples/config.example.json](examples/config.example.json) shows the format.

### Per-project config fields

`cgpt-bridge add-project` only exposes `--asset-dir` and `--staging-dir` as flags. Three more per-project settings exist but are configured by editing `config.json` directly — there is no CLI flag for them yet:

```json
{
  "projects": {
    "my-project": {
      "python_executable": "/absolute/path/to/venv/bin/python",
      "command_allowlist": ["pytest", "ruff", "npm"],
      "protected_branches": ["main", "master"]
    }
  }
}
```

- `python_executable` — interpreter used by `python_run`/`python_compile`/`python_behavior_diff` and the `dependency_inspect` Python path; defaults to the interpreter running the bridge if left empty.
- `command_allowlist` — executables `run_command` (and `command_behavior_diff`) is permitted to run; empty by default, so `run_command` is rejected until you add entries here.
- `protected_branches` — branches `delete_branch` and `delete_merged_branches` refuse to delete; defaults to `["main", "master"]`.

## Custom GPT setup

1. Start the bridge.
2. Publish its loopback endpoint through a tunnel you trust, with authentication preserved.
3. Run `cgpt-bridge schema --server-url https://your-tunnel.example` and add the JSON to Custom GPT **Actions**.
4. Set authentication to a bearer token using the value from your local config file.

Custom GPT Actions cannot attach a local screenshot into the current chat. Never expose a bridge without authentication or register project roots you do not intend the GPT to access.

## Actions

Every Action maps to one route and takes an `operation` field that selects the behavior; the authoritative operation list lives in [`src/cgpt_bridge/schema.py`](src/cgpt_bridge/schema.py) (`_ACTIONS`). `bridgeEdit`, `bridgeAsset`, `bridgeGit`, and `bridgeValidate` are marked `x-openai-isConsequential` in the generated schema, since each can execute code, mutate files, or mutate Git state.

| Action | Route | Operations |
| --- | --- | --- |
| `bridgeRead` | `/bridge/read` | `projects`, `tree`, `read`, `search`, `metadata`, `read_many`, `batch_metadata`, `find_duplicate_blocks`, `find_python_references`, `find_related_tests` |
| `bridgeEdit` | `/bridge/edit` | `create`, `write`, `replace`, `patch`, `delete`, `apply_patch`, `trash_tree`, `split_file`, `project_replace`, `transaction`, `preview_transaction` |
| `bridgeAsset` | `/bridge/asset` | `create_binary`, `write_binary`, `import`, `metadata`, `image_inspect`, `validate`, `delete` |
| `bridgeValidate` | `/bridge/validate` | `run`, `python_run`, `python_compile`, `discover_commands`, `run_command`, `dependency_inspect`, `repeat_validation`, `command_behavior_diff`, `python_behavior_diff` |
| `bridgeGit` | `/bridge/git` | `status`, `diff`, `branches`, `log`, `worktrees`, `stage`, `commit`, `unstage`, `create_branch`, `switch_branch`, `delete_branch`, `delete_merged_branches`, `merge_branch`, `abort_merge`, `fast_forward_branch`, `list_conflicts`, `checkout_ours`, `checkout_theirs`, `resolve_delete_modify`, `stash_list`, `stash_push`, `stash_show`, `stash_drop`, `stash_apply`, `stash_pop`, `stash_branch`, `cherry_pick`, `cherry_pick_abort`, `cherry_pick_continue`, `identity`, `set_identity`, `restore_path`, `read_at_ref`, `show_commit`, `changed_files`, `diff_refs`, `merge_base`, `is_ancestor`, `ahead_behind`, `worktree_add`, `worktree_remove`, `worktree_prune` |
| `bridgeAdmin` | `/bridge/admin` | `status`, `audit`, `backups`, `consent` |

`bridgeAsset import` accepts only a basename located in a user-configured staging directory. Binary create/write accepts PNG (with structural verification) or opaque binary data, is limited to 8 MiB, and requires SHA-256 when replacing an existing file. Every delete (and `trash_tree`) moves content to bridge-owned trash instead of deleting it. Named validation runs only literal command arrays stored in your local configuration.

### File and search additions (`bridgeRead` / `bridgeEdit`)

- `read_many` / `batch_metadata` — batch reads or metadata lookups across several paths in one call, with a per-item error instead of a whole-batch failure.
- `search` gained a `mode` (`content`, `files`, or `count`), cursor-based pagination, and multiple snippet matches per file (`max_matches_per_file`).
- `apply_patch` applies a unified diff to a single file (SHA-256 required, same as `write`/`patch`).
- `trash_tree` moves a whole untracked directory to bridge-owned trash; it refuses directories that contain Git-tracked content unless you pass `require_untracked=false`.

### Execution and validation (`bridgeValidate`)

Backed by [`src/cgpt_bridge/execution.py`](src/cgpt_bridge/execution.py):

- `run` — run one of the named commands from your project's `validation` config (unchanged from earlier releases).
- `python_run` / `python_compile` — execute or `py_compile` a Python file and get back parsed tracebacks/diagnostics plus raw stdout/stderr, instead of just an exit code.
- `discover_commands` — find runnable project commands from a Makefile, `pyproject.toml` scripts, and a `scripts/` directory.
- `run_command` — run a single allowlisted executable with arguments; the executable must already be listed in that project's `command_allowlist`, or the call is rejected.
- `dependency_inspect` — inspect Python (`pip`) or Node (`npm`) dependencies: `tree`, `outdated`, or `why` a package is pulled in.
- `repeat_validation` — re-run a Python target N times to catch flaky/non-deterministic behavior.
- `command_behavior_diff` / `python_behavior_diff` — run the same command (or Python target) against two Git refs, each checked out into an isolated temporary worktree, and diff the results.

### Refactoring (`bridgeRead` / `bridgeEdit`)

Backed by [`src/cgpt_bridge/refactor.py`](src/cgpt_bridge/refactor.py):

- `find_duplicate_blocks` — scan text files under a prefix for repeated line blocks (tunable `min_lines`, `min_chars`, `max_occurrences`).
- `split_file` — split one file into several at symbol boundaries.
- `project_replace` — project-wide find/replace (plain text or regex), with a dry-run preview before `apply=true` writes anything.
- `find_python_references` — AST-based lookup of where a Python symbol is referenced across the project.
- `find_related_tests` — heuristic mapping from a source symbol/file to the test files that most likely cover it.

### Transactions (`bridgeEdit`)

Backed by [`src/cgpt_bridge/transactions.py`](src/cgpt_bridge/transactions.py): `transaction` applies a batch of file edits (`write`, `patch_lines`, or `apply_patch` per file, up to 50 operations) atomically across multiple files — any failure rolls back every write already made in that same call. `preview_transaction` runs the same batch as a dry run: it returns a diff and a Python syntax check per file without writing anything.

### Git (`bridgeGit`)

Backed by [`src/cgpt_bridge/git_ops.py`](src/cgpt_bridge/git_ops.py), on top of the original status/diff/log/stage/commit/worktrees:

- Branches — `create_branch`, `switch_branch`, `delete_branch`, `delete_merged_branches`, `fast_forward_branch`.
- Merging — `merge_branch` (mode `default`/`ff-only`/`no-ff`) returns a structured conflict response (`conflict`, `conflicts`, `merge_in_progress`) instead of raising when the merge conflicts; `abort_merge` cancels an in-progress merge.
- Cherry-pick — `cherry_pick`, `cherry_pick_abort`, `cherry_pick_continue`.
- Stash — `stash_push`, `stash_list`, `stash_show`, `stash_drop`, `stash_apply`, `stash_pop`, `stash_branch`.
- Worktrees — `worktree_add`, `worktree_remove`, `worktree_prune`.
- Conflict resolution — `list_conflicts`, `checkout_ours`, `checkout_theirs`, `resolve_delete_modify`.
- Ref inspection — `merge_base`, `is_ancestor`, `ahead_behind`, `show_commit`, `changed_files`, `diff_refs`, `read_at_ref`, `restore_path`.
- Identity — `identity` (read) and `set_identity` (per-project `user.name`/`user.email`).

Remote operations (push/pull/fetch/clone) are not exposed — every Git operation stays local to the registered project root.

## Non-goals

CGPT Bridge intentionally has no Godot integration, desktop UI control, mouse/keyboard automation, screenshots, visual review, or external vision calls — this class of feature is inherently Windows-only (Godot/visual UI automation), and cross-platform correctness is a hard requirement for this project. There is also no bundled tunnel provider and no remote Git operations (push/pull/fetch/clone). Code execution exists (`python_run`, `run_command`, and the behavior-diff operations) but is deliberately narrow: no shell interpretation, and arbitrary executables only run if you explicitly add them to a project's `command_allowlist`.

## Development

```bash
python -m unittest discover -s tests -v
python -m pip install .
python scripts/check_release_hygiene.py
```

See [README_RU.md](README_RU.md), [SECURITY.md](SECURITY.md), and [CONTRIBUTING.md](CONTRIBUTING.md).
