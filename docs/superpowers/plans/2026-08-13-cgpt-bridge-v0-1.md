# CGPT Bridge v0.1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an installable, Aetas-independent, safe local bridge with a seven-action OpenAPI facade.

**Architecture:** The Python package keeps configuration, path safety, consent state, and audit logging in a platform data directory. A loopback HTTP server exposes the fixed seven-action facade; core project, Git, and configured validation operations are called only through whitelists.

**Tech Stack:** Python 3.11+, standard library, `unittest`, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-08-13-cgpt-bridge-design.md`

## Global Constraints

- Ship under MIT and never commit personal project paths, API keys, tunnel URLs, logs, screenshots, or runtime state.
- Use only the Python standard library in v0.1.
- Bind the HTTP API to `127.0.0.1` by default.
- Expose exactly seven OpenAPI Actions.
- Reject API-provided shell commands; validation may only use named templates in project configuration.
- Require separate local gates for writes and UI control.

---

### Task 1: Package, configuration, and state

**Files:**
- Create: `pyproject.toml`, `src/cgpt_bridge/__init__.py`, `src/cgpt_bridge/config.py`, `src/cgpt_bridge/state.py`, `tests/test_config.py`

**Interfaces:**
- Produces `BridgeConfig.load(path)`, `BridgeConfig.save()`, `BridgeConfig.add_project(id, root)`, and `StatePaths.for_current_user()`.

- [ ] Write a failing test that initializes a config, adds a resolved project root, and rejects a missing path.
- [ ] Run `python -m unittest tests.test_config -v` and confirm the missing module failure.
- [ ] Implement JSON configuration and platform user-state directories with a generated token.
- [ ] Re-run the test until it passes.
- [ ] Commit `feat: add universal bridge configuration`.

### Task 2: Path safety, consent, and audit

**Files:**
- Create: `src/cgpt_bridge/safety.py`, `src/cgpt_bridge/audit.py`, `tests/test_safety.py`

**Interfaces:**
- Produces `resolve_project_path(project, relative_path)`, `require_write_consent()`, `require_ui_consent()`, and `AuditLog.append(event, project, details)`.

- [ ] Write failing tests for traversal, secret filenames, a write operation with consent disabled, and SHA-required deletion.
- [ ] Run `python -m unittest tests.test_safety -v` and confirm expected failures.
- [ ] Implement root containment, secret-file filtering, separate local flags, SHA-256, audit JSONL, and trash moves.
- [ ] Re-run the test until it passes.
- [ ] Commit `feat: add safe project operations`.

### Task 3: Read, edit, asset, Git, and validation services

**Files:**
- Create: `src/cgpt_bridge/services.py`, `tests/test_services.py`, `examples/config.example.json`

**Interfaces:**
- Produces `BridgeServices.read`, `edit`, `asset`, `git`, and `validate` methods that take a registered project id plus whitelisted operation.

- [ ] Write failing tests using a temporary Git repository and a configured `python --version` validation template.
- [ ] Run `python -m unittest tests.test_services -v` and confirm services are unavailable.
- [ ] Implement bounded text operations, PNG metadata, `git status`, and named validation templates with placeholder-free fixed argument lists.
- [ ] Re-run the test until it passes.
- [ ] Commit `feat: add core project services`.

### Task 4: Seven-action OpenAPI server and CLI

**Files:**
- Create: `src/cgpt_bridge/api.py`, `src/cgpt_bridge/schema.py`, `src/cgpt_bridge/cli.py`, `tests/test_api.py`

**Interfaces:**
- Produces console command `cgpt-bridge` with `init`, `add-project`, `start`, `schema`, `writes`, and `ui` subcommands; emits `OPENAPI_READY.json` with seven operation IDs.

- [ ] Write failing integration tests for `/health`, token authentication, `bridgeRead`, and exactly seven schema operation IDs.
- [ ] Run `python -m unittest tests.test_api -v` and confirm expected failure.
- [ ] Implement loopback server, compact facade routing, authentication, schema generation, and CLI parsing.
- [ ] Re-run the test until it passes.
- [ ] Commit `feat: add seven-action local API`.

### Task 5: Documentation and GitHub release hygiene

**Files:**
- Create: `README.md`, `README_RU.md`, `LICENSE`, `NOTICE`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `.gitignore`, `.github/workflows/tests.yml`

**Interfaces:**
- Documents clean installation, local-first security, Custom GPT setup, and supported platform boundaries.

- [ ] Add a secret-scanning test command that checks tracked files do not contain configuration/runtime artifacts.
- [ ] Write installation, configuration, schema, and safe-use documentation in English and Russian.
- [ ] Add MIT license and contribution/security policies with a clear pre-release contact placeholder.
- [ ] Add CI for Windows, macOS, and Ubuntu that runs the standard-library test suite.
- [ ] Run the full test and hygiene checks locally.
- [ ] Commit `docs: prepare public CGPT Bridge release`.

### Task 6: Release verification and handoff

**Files:**
- Modify: `README.md`, `docs/superpowers/plans/2026-08-13-cgpt-bridge-v0-1.md`

- [ ] Build a clean virtual environment and install the package.
- [ ] Run `cgpt-bridge init`, add a temporary project, generate a schema, and run the test suite.
- [ ] Check `git status`, `git diff --check`, tracked secrets, and the exact seven-action count.
- [ ] Commit `chore: verify v0.1 release candidate`.
- [ ] Ask the repository owner for the GitHub repository URL or permission to create one before any public push.
