# CGPT Bridge

CGPT Bridge is a local, self-hosted safety boundary between a Custom GPT Action and directories you explicitly select. It provides a compact seven-action OpenAPI facade for project reads, consent-gated text edits, named validation commands, and safe Git inspection.

> **Status: v0.1 pre-release.** The portable core is ready for testing. Asset processing, Godot integration, and desktop UI control are planned adapters and are not yet exposed by the public server.

## Safety model

- The server binds to `127.0.0.1` by default.
- Every project root is explicitly registered by you.
- Requests cannot provide arbitrary shell commands.
- Writes require a separate local toggle.
- Project traversal and common secret-bearing paths are rejected.
- The generated Action token stays in your local state directory and is never included in the schema.

## Install

Requires Python 3.11 or later and Git for Git operations.

```bash
python -m pip install .
cgpt-bridge init
cgpt-bridge add-project my-project /absolute/path/to/project
cgpt-bridge schema --server-url https://your-authenticated-tunnel.example > OPENAPI_READY.json
cgpt-bridge start
```

On Windows use an absolute path such as `C:\Projects\my-project`.

## Custom GPT setup

1. Start the bridge.
2. Publish its loopback endpoint through a tunnel you trust, with authentication preserved.
3. Run `cgpt-bridge schema --server-url https://your-tunnel.example` and add the JSON to Custom GPT **Actions**.
4. Set authentication to a bearer token using the value from your local config file.

Custom GPT Actions cannot attach a local screenshot into the current chat. Never expose a bridge without authentication or register project roots you do not intend the GPT to access.

## v0.1 Actions

The schema intentionally remains at seven Actions. Their currently supported operations are `read`, `write`, `metadata`, `run`, `status` (Git), `status` (bridge administration), and `status` (visual adapter availability). A visual `unsupported` response means no desktop adapter has been installed; it is not a failed screenshot capture.

## Development

```bash
python -m unittest discover -s tests -v
python -m pip install .
```

See [README_RU.md](README_RU.md), [SECURITY.md](SECURITY.md), and [CONTRIBUTING.md](CONTRIBUTING.md).
