# CGPT Bridge v1.0 Core Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a stable, cross-platform, six-Action CGPT Bridge release with safe project, asset, Git, validation, and administration operations.

**Architecture:** Split the current minimal services into bounded file, asset, Git, validation, and admin services sharing one project registry and safety layer. The loopback HTTP server only dispatches documented operations; OpenAPI operation enums are generated from the same route table.

**Tech Stack:** Python 3.11+, Python standard library, `unittest`, `pipx`, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-08-13-v1-core-release-design.md`

## Global Constraints

- Expose exactly six public Custom GPT Action IDs; do not include `bridgeVisual`.
- Use only Python standard-library runtime dependencies.
- Bind the server to `127.0.0.1`; never add arbitrary shell, remote, UI, Godot, or vision control.
- Keep personal paths, tokens, runtime files, logs, backups, screenshots, and generated schemas out of Git.
- All API paths stay below an explicitly registered project root and reject symlinks, traversal, hidden Git data, secrets, and oversized content.
- Text and binary changes require independent local write consent; replacement requires the current SHA-256 and creates a backup or trash entry.

---

### Task 1: Project configuration, path policy, and CLI doctor

**Files:**
- Modify: `src/cgpt_bridge/config.py`, `src/cgpt_bridge/safety.py`, `src/cgpt_bridge/cli.py`, `tests/test_config.py`, `tests/test_safety.py`
- Create: `tests/test_cli.py`

**Interfaces:**
- Produces `ProjectConfig(root: Path, asset_dirs: tuple[str, ...], staging_dirs: tuple[Path, ...], validation: dict[str, list[str]])`.
- Produces `BridgeConfig.project(project_id) -> ProjectConfig` and `doctor_report(config) -> dict[str, object]`.

- [ ] **Step 1: Write failing configuration and doctor tests**

```python
def test_project_config_rejects_asset_and_staging_paths_outside_the_registered_root():
    config.add_project("demo", root, asset_dirs=["../outside"])
    # expected: ValueError("Path escapes")

def test_doctor_reports_missing_git_and_configured_validation_executables():
    report = doctor_report(config)
    self.assertIn("checks", report)
    self.assertTrue(any(check["name"] == "git" for check in report["checks"]))
```

- [ ] **Step 2: Run the tests and confirm missing interfaces fail**

Run: `python -m unittest -v tests.test_config tests.test_safety tests.test_cli`

Expected: FAIL because `ProjectConfig` and `doctor_report` are unavailable.

- [ ] **Step 3: Implement typed project configuration and doctor**

```python
@dataclass(frozen=True)
class ProjectConfig:
    root: Path
    asset_dirs: tuple[str, ...] = ("assets",)
    staging_dirs: tuple[Path, ...] = ()
    validation: dict[str, list[str]] = field(default_factory=dict)

def doctor_report(config: BridgeConfig) -> dict[str, object]:
    return {"ok": all(check["ok"] for check in checks), "checks": checks}
```

Validate all configured relative paths through `resolve_project_path`; validate staging paths exist but do not place them inside API-provided paths.

- [ ] **Step 4: Re-run the focused test set**

Run: `python -m unittest -v tests.test_config tests.test_safety tests.test_cli`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/cgpt_bridge/config.py src/cgpt_bridge/safety.py src/cgpt_bridge/cli.py tests/test_config.py tests/test_safety.py tests/test_cli.py
git commit -m "feat: add validated project profiles and doctor"
```

### Task 2: Bounded text editing and project read operations

**Files:**
- Modify: `src/cgpt_bridge/services.py`, `src/cgpt_bridge/api.py`, `src/cgpt_bridge/schema.py`, `tests/test_services.py`, `tests/test_api.py`

**Interfaces:**
- Produces `FileService.projects()`, `tree(project_id, path, max_depth, limit)`, `search(project_id, query, path)`, `create`, `write`, `replace`, `patch`, and `delete`.
- `write` and every mutation take `expected_sha256: str | None`; existing files require the exact current checksum.

- [ ] **Step 1: Write failing file-operation tests**

```python
def test_tree_and_search_do_not_escape_project_root():
    self.assertEqual(["src/app.py"], services.tree("demo", "src", max_depth=2, limit=10)["paths"])
    self.assertEqual(["src/app.py"], services.search("demo", "needle", "src")["paths"])

def test_replace_and_patch_require_the_current_checksum():
    with self.assertRaisesRegex(ValueError, "expected_sha256"):
        services.replace("demo", "readme.txt", "old", "new", expected_sha256="stale")
```

- [ ] **Step 2: Run the file-operation tests and confirm they fail**

Run: `python -m unittest -v tests.test_services tests.test_api`

Expected: FAIL because tree/search/replace/patch/delete dispatch is unavailable.

- [ ] **Step 3: Implement bounded project file service and dispatch**

```python
MAX_TREE_ENTRIES = 800
MAX_SEARCH_RESULTS = 200

def patch(project_id: str, path: str, start_line: int, end_line: int, replacement: str, expected_sha256: str) -> dict[str, object]:
    # bounds-check lines, create backup, atomically replace, return new sha256
```

Use one shared text allowlist, max 1 MiB text input/output and 400 line reads. `delete` must call `move_to_trash` rather than unlinking a project file.

- [ ] **Step 4: Generate the schema and re-run tests**

Run: `python -m unittest -v tests.test_services tests.test_api`

Expected: PASS; `bridgeRead` and `bridgeEdit` operation enums match dispatcher behavior.

- [ ] **Step 5: Commit**

```bash
git add src/cgpt_bridge/services.py src/cgpt_bridge/api.py src/cgpt_bridge/schema.py tests/test_services.py tests/test_api.py
git commit -m "feat: complete safe text project operations"
```

### Task 3: Binary asset service

**Files:**
- Create: `src/cgpt_bridge/assets.py`, `tests/test_assets.py`
- Modify: `src/cgpt_bridge/services.py`, `src/cgpt_bridge/api.py`, `src/cgpt_bridge/schema.py`

**Interfaces:**
- Produces `AssetService.create_binary`, `write_binary`, `import_staged`, `metadata`, `inspect_image`, `validate`.
- `create_binary(project_id, path, base64_content, mime_type)` and `write_binary(..., expected_sha256)` permit only configured asset directories.

- [ ] **Step 1: Write failing asset tests**

```python
def test_create_binary_accepts_a_valid_png_only_below_a_configured_asset_directory():
    result = assets.create_binary("demo", "assets/icon.png", ONE_PIXEL_PNG_BASE64, "image/png")
    self.assertEqual("image/png", result["mime_type"])
    with self.assertRaisesRegex(ValueError, "asset directory"):
        assets.create_binary("demo", "outside/icon.png", ONE_PIXEL_PNG_BASE64, "image/png")

def test_overwriting_binary_requires_current_sha_and_delete_moves_it_to_trash():
    # expected: stale SHA rejected; correct SHA returns trash_path
```

- [ ] **Step 2: Run the asset tests and confirm missing asset service fails**

Run: `python -m unittest -v tests.test_assets`

Expected: FAIL because `cgpt_bridge.assets` does not exist.

- [ ] **Step 3: Implement standard-library asset handling**

```python
def inspect_png(data: bytes) -> dict[str, object]:
    # validate PNG signature/IHDR; return width, height, alpha and mime_type

def import_staged(project_id: str, source_name: str, destination_path: str, expected_sha256: str | None) -> dict[str, object]:
    # source_name is a basename in configured staging dirs; never accepts arbitrary absolute API source paths
```

Limit binary payloads to 8 MiB. Validate base64 strictly, MIME signature, configured asset root, and replacement SHA. Return SHA-256, byte count, MIME type, and image fields where available.

- [ ] **Step 4: Connect `bridgeAsset` and run tests**

Run: `python -m unittest -v tests.test_assets tests.test_api`

Expected: PASS; schema exposes exactly `create_binary`, `write_binary`, `import`, `metadata`, `image_inspect`, `validate`.

- [ ] **Step 5: Commit**

```bash
git add src/cgpt_bridge/assets.py src/cgpt_bridge/services.py src/cgpt_bridge/api.py src/cgpt_bridge/schema.py tests/test_assets.py tests/test_api.py
git commit -m "feat: add safe binary asset operations"
```

### Task 4: Configured validation and conservative Git adapter

**Files:**
- Create: `src/cgpt_bridge/git_ops.py`, `tests/test_git_ops.py`
- Modify: `src/cgpt_bridge/services.py`, `src/cgpt_bridge/api.py`, `src/cgpt_bridge/schema.py`, `tests/test_services.py`, `tests/test_api.py`

**Interfaces:**
- Produces `GitService.status`, `diff`, `branches`, `log`, `worktrees`, `stage`, `commit`.
- Produces `ValidationService.run(project_id, task)` using `ProjectConfig.validation` literal command arrays.

- [ ] **Step 1: Write failing Git and validation tests**

```python
def test_git_stage_and_commit_require_write_consent_and_explicit_paths():
    with self.assertRaisesRegex(PermissionError, "Writes disabled"):
        git.stage("demo", ["readme.txt"])
    with self.assertRaisesRegex(ValueError, "outside"):
        git.stage("demo", ["../secret.txt"])

def test_validation_uses_the_configured_literal_command_without_api_arguments():
    result = validation.run("demo", "unit_tests")
    self.assertEqual(0, result["exit_code"])
```

- [ ] **Step 2: Run the focused tests and confirm missing operations fail**

Run: `python -m unittest -v tests.test_git_ops tests.test_services tests.test_api`

Expected: FAIL because diff/branches/log/worktrees/stage/commit dispatch is unavailable.

- [ ] **Step 3: Implement fixed-argument Git and validation adapters**

```python
def commit(project_id: str, message: str) -> dict[str, object]:
    if not 1 <= len(message) <= 200:
        raise ValueError("Commit message must contain from 1 to 200 characters.")
    return run_git(root, ["commit", "-m", message])
```

Use `subprocess.run(..., shell=False)`, command timeouts, bounded output, and selected repository roots only. Do not implement switch, merge, remote, fetch, push, stash, or raw Git arguments.

- [ ] **Step 4: Re-run tests**

Run: `python -m unittest -v tests.test_git_ops tests.test_services tests.test_api`

Expected: PASS and schema enums exactly equal the supported operations.

- [ ] **Step 5: Commit**

```bash
git add src/cgpt_bridge/git_ops.py src/cgpt_bridge/services.py src/cgpt_bridge/api.py src/cgpt_bridge/schema.py tests/test_git_ops.py tests/test_services.py tests/test_api.py
git commit -m "feat: add conservative Git and validation adapters"
```

### Task 5: Admin, OpenAPI contract, documentation, and release verification

**Files:**
- Modify: `src/cgpt_bridge/audit.py`, `src/cgpt_bridge/cli.py`, `src/cgpt_bridge/schema.py`, `README.md`, `README_RU.md`, `examples/config.example.json`, `.github/workflows/tests.yml`, `tests/test_api.py`, `tests/test_cli.py`
- Create: `scripts/check_release_hygiene.py`, `tests/test_admin.py`
- Delete: none

**Interfaces:**
- Produces `AdminService.status`, `audit(limit)`, `backups(limit)`, `consent(action)`.
- Produces CLI commands `doctor` and `schema --server-url` and a release hygiene checker returning exit code zero only for clean tracked content.

- [ ] **Step 1: Write failing admin and release tests**

```python
def test_admin_audit_omits_token_content_and_returns_bounded_recent_events():
    events = admin.audit(limit=2)
    self.assertLessEqual(len(events["events"]), 2)
    self.assertNotIn(config.token, json.dumps(events))

def test_generated_schema_exposes_only_six_implemented_action_ids():
    self.assertEqual(EXPECTED_SIX_ACTION_IDS, action_ids(build_schema("https://example.test")))
```

- [ ] **Step 2: Run release tests and confirm expected failure**

Run: `python -m unittest -v tests.test_admin tests.test_api tests.test_cli`

Expected: FAIL because bounded admin operations and the six-action contract are unavailable.

- [ ] **Step 3: Implement admin service, six-action schema, CLI doctor, and hygiene checker**

```python
EXPECTED_ACTION_IDS = {
    "bridgeRead", "bridgeEdit", "bridgeAsset", "bridgeValidate", "bridgeGit", "bridgeAdmin"
}

def check_tracked_files(repo_root: Path) -> list[str]:
    # return prohibited tracked paths; never inspect ignored user-state content
```

Rewrite both READMEs to list only v1.0 operations and explicit non-goals. Document `pipx install`, state directory locations, consent toggles, staging configuration, exact Action setup, and no visual/Godot support.

- [ ] **Step 4: Run full tests, installation, and hygiene verification**

Run:

```bash
python -m unittest discover -s tests -v
python -m pip install .
cgpt-bridge --help
cgpt-bridge doctor
python scripts/check_release_hygiene.py
git diff --check
```

Expected: all tests pass, six actions generated, package installs, and hygiene checker exits zero.

- [ ] **Step 5: Commit**

```bash
git add src/cgpt_bridge/audit.py src/cgpt_bridge/cli.py src/cgpt_bridge/schema.py README.md README_RU.md examples/config.example.json .github/workflows/tests.yml scripts/check_release_hygiene.py tests/test_admin.py tests/test_api.py tests/test_cli.py
git commit -m "docs: prepare CGPT Bridge v1 release"
```

### Task 6: Final release candidate validation

**Files:**
- Modify: `pyproject.toml`, `README.md`

- [ ] **Step 1: Set version to `1.0.0` and write a concise v1.0 changelog section**

```toml
[project]
version = "1.0.0"
```

- [ ] **Step 2: Build a new unique temporary virtual environment and install the repository**

Run: `python -m venv <unique-temp-dir>` followed by `<unique-temp-dir>/python -m pip install .`

Expected: installation succeeds with no runtime dependency beyond standard library.

- [ ] **Step 3: Smoke-test the installed CLI against a new temporary state/project directory**

Run: `init`, `add-project`, `doctor`, `schema --server-url https://example.test`; parse generated JSON and assert six action IDs.

- [ ] **Step 4: Run final repository verification**

Run:

```bash
python -m unittest discover -s tests -v
python scripts/check_release_hygiene.py
git diff --check
git status --short
```

Expected: tests and hygiene pass, diff check is empty, and only intentionally staged release files remain.

- [ ] **Step 5: Commit and tag locally**

```bash
git add pyproject.toml README.md
git commit -m "release: CGPT Bridge v1.0.0"
git tag -a v1.0.0 -m "CGPT Bridge v1.0.0"
```

Do not push or create a GitHub release until the repository owner gives a GitHub URL or explicit authenticated publishing authority.
