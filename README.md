# CGPT Bridge

CGPT Bridge is a local, self-hosted safety boundary between a Custom GPT Action and directories you explicitly select. Version 1.0 provides six compact Actions for project files, binary assets, validation, Git, and bridge administration.

## Safety model

- The server binds to `127.0.0.1` by default.
- Every project root is explicitly registered by you.
- Requests cannot provide arbitrary shell commands.
- Text, asset, stage, and commit changes require a local write toggle.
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

## Custom GPT setup

1. Start the bridge.
2. Publish its loopback endpoint through a tunnel you trust, with authentication preserved.
3. Run `cgpt-bridge schema --server-url https://your-tunnel.example` and add the JSON to Custom GPT **Actions**.
4. Set authentication to a bearer token using the value from your local config file.

Custom GPT Actions cannot attach a local screenshot into the current chat. Never expose a bridge without authentication or register project roots you do not intend the GPT to access.

## v1.0 Actions

| Action | Operations |
| --- | --- |
| `bridgeRead` | `projects`, `tree`, `read`, `search`, `metadata` |
| `bridgeEdit` | `create`, `write`, `replace`, `patch`, `delete` |
| `bridgeAsset` | `create_binary`, `write_binary`, `import`, `metadata`, `image_inspect`, `validate`, `delete` |
| `bridgeValidate` | `run` |
| `bridgeGit` | `status`, `diff`, `branches`, `log`, `worktrees`, `stage`, `commit` |
| `bridgeAdmin` | `status`, `audit`, `backups`, `consent` |

`bridgeAsset import` accepts only a basename located in a user-configured staging directory. Binary create/write accepts PNG (with structural verification) or opaque binary data, is limited to 8 MiB, and requires SHA-256 when replacing an existing file. Every delete moves a file to bridge-owned trash. PNG validation and inspection are included in v1.0. Validation runs only literal command arrays stored in your local configuration.

## Non-goals

CGPT Bridge v1.0 intentionally has no Godot integration, desktop UI control, mouse/keyboard automation, screenshots, visual review, external vision calls, arbitrary shell, remote Git operations, or bundled tunnel provider.

## Development

```bash
python -m unittest discover -s tests -v
python -m pip install .
python scripts/check_release_hygiene.py
```

See [README_RU.md](README_RU.md), [SECURITY.md](SECURITY.md), and [CONTRIBUTING.md](CONTRIBUTING.md).
