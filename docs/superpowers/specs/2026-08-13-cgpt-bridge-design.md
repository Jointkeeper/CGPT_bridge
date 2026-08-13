# CGPT Bridge v0.1 Design

## Purpose

CGPT Bridge is a local, self-hosted bridge that lets a Custom GPT use a narrowly scoped OpenAPI Action API to work with user-selected project directories. It is not tied to Aetas, Godot, a single programming language, or a hosted service.

The first public release targets Windows, macOS, and Linux for project and Git operations. Godot validation and desktop UI control are optional adapters. Windows is the only supported UI-control adapter in v0.1.

## Product boundaries

CGPT Bridge provides:

- explicit registration of one or more local project roots;
- read-only project inspection, text-file editing, Git inspection, and configured validation commands;
- binary asset operations limited to registered project roots;
- an OpenAPI document containing seven compact Custom GPT Actions;
- local consent toggles for write operations and desktop UI control;
- audit logs, backups, and trash stored outside user projects;
- an optional local visual-review adapter that submits one captured PNG to a separately configured vision provider.

CGPT Bridge does not provide:

- arbitrary shell access from a chat model;
- automatic discovery or exposure of all disks/directories;
- any bundled API key, tunnel token, personal configuration, screenshot, or project content;
- a promise that Custom GPT Actions can attach a local image to the current chat message.

## Repository layout

```text
cgpt-bridge/
  src/cgpt_bridge/          Python package
    core/                   configuration, paths, consent and audit
    api/                    HTTP/OpenAPI facade
    adapters/               optional Git, Godot and desktop integrations
  tests/                    platform-independent tests
  examples/                 redacted configuration and GPT instruction samples
  docs/                     installation, security, API and adapter guides
  scripts/                  development/release helpers
```

Runtime state is placed in a user data directory selected by the platform; it never belongs in a repository checkout or registered project root.

## Configuration and onboarding

`cgpt-bridge init` creates a configuration file with a randomly generated Action token and no projects. `cgpt-bridge add-project` requires an explicit id and absolute directory; it validates that the directory exists and records only its resolved path and optional adapters.

The configuration format is JSON in v0.1 so users can edit it without extra dependencies. A checked-in `examples/config.example.json` contains no private paths, tokens, or remote URLs.

## API model

The OpenAPI schema exposes exactly seven Actions:

1. `bridgeRead`
2. `bridgeEdit`
3. `bridgeAsset`
4. `bridgeValidate`
5. `bridgeGit`
6. `bridgeAdmin`
7. `bridgeVisual`

Each Action contains a whitelisted `operation`/`action` discriminator. Requests must name a registered project. The API server binds to loopback by default. Publishing it through a user-selected authenticated tunnel is documented but not bundled as a mandatory dependency.

## Safety model

Every path is resolved beneath the selected project root, rejects symlinks and traversal, and rejects secret-bearing files. Reads, writes, asset writes, and UI control have separate allowlists and consent gates.

Writes require a local toggle. Deletes move files to bridge-managed trash and require the expected SHA-256 checksum. Every operation emits a local JSONL audit event without tokens or source content. UI control is disabled by default and applies only to a child process launched by the bridge.

## Adapters

Core functionality is adapter-independent.

- Git adapter: invokes the local Git executable with fixed argument lists.
- Validation adapter: runs only named, configured command templates; no raw command argument is accepted from the API.
- Godot adapter: discovers an explicitly configured `project.godot`, supports headless import validation, and may launch one managed process.
- Desktop adapter: v0.1 implements managed-window capture/input only on Windows. macOS and Linux return a clear unsupported-adapter response; their support is a future extension.
- Vision adapter: disabled unless the user sets a provider key locally. It sends a single selected capture as an image input and returns provider text only.

## Licensing and publication

The repository uses MIT. It includes `LICENSE`, `NOTICE`, `SECURITY.md`, `CONTRIBUTING.md`, a code of conduct, and a responsible disclosure contact placeholder that must be replaced before the first GitHub release.

The initial GitHub release is public, but publishing requires an explicit user-owned GitHub repository/organization and authenticated push. No automatic public push occurs.

## v0.1 acceptance criteria

- A user can install CGPT Bridge on a clean supported Python environment and run `init`, `add-project`, `start`, and `schema`.
- The generated schema has exactly seven Actions and never embeds a user token.
- A project outside the configured roots cannot be read, edited, imported into, or used as a validation working directory.
- Writes and UI control are denied until their independent local toggles are enabled.
- Git status and configured validation work without Aetas-specific names or paths.
- The test suite runs on all three desktop operating systems; UI-control tests are Windows-only and skipped elsewhere.
- The repository passes secret scanning before its first push.
