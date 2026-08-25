from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from cgpt_bridge.config import BridgeConfig, ProjectConfig
from cgpt_bridge.safety import Consent, resolve_project_path
from cgpt_bridge.constants import _IGNORED_PARTS

MAX_COMMAND_OUTPUT = 120_000
PYTHON_SUFFIXES = {".py", ".pyi", ".pytxt"}

_MAX_ARGV_TOKENS = 12
_MAX_ARGV_TOKEN_LENGTH = 200
_UNSAFE_ARGV_PATTERN = re.compile(r"[\x00-\x1f;|&`]")
_UNSAFE_REF_PATTERN = re.compile(r"[\x00-\x1f\s]")
_COMMAND_ENV_ALLOWLIST_MAX = 20

_SCRIPT_INTERPRETERS = {".sh": "bash", ".bash": "bash", ".ps1": "powershell", ".js": "node"}
_SCRIPT_SUFFIXES = {".sh", ".bash", ".py", ".ps1", ".js", ".pytxt"}
_MAKE_TARGET = re.compile(r"^([A-Za-z0-9_.\-%]+)\s*:(?!=)")
_PYPROJECT_SCRIPT_SECTION = re.compile(r"^\[(project\.scripts|tool\.poetry\.scripts)\]\s*$")
_PYPROJECT_SCRIPT_LINE = re.compile(r'^([A-Za-z0-9_.\-]+)\s*=\s*["\'](.+?)["\']')

_PYTHON_TRACEBACK_START = re.compile(r"^Traceback \(most recent call last\):\s*$")
_PYTHON_TRACEBACK_FRAME = re.compile(r'^\s*File "(.+?)", line (\d+)(?:, in (.+?))?\s*$')
_PYTHON_TRACEBACK_EXCEPTION = re.compile(r"^([A-Za-z_][\w.]*)\s*:\s*(.*)$")


def _which(name: str) -> str:
    executable = shutil.which(name)
    if executable:
        return executable
    if os.name == "nt" and not name.lower().endswith(".cmd"):
        executable = shutil.which(name + ".cmd")
        if executable:
            return executable
    raise FileNotFoundError(f"Executable not found: {name}")


def _resolve_python_executable(project: ProjectConfig) -> str:
    if project.python_executable:
        return project.python_executable
    return sys.executable or _which("python")


def _validate_argv_tokens(args: list[str] | None) -> list[str]:
    if not args:
        return []
    if not isinstance(args, list) or len(args) > _MAX_ARGV_TOKENS:
        raise ValueError(f"args must be a list of at most {_MAX_ARGV_TOKENS} plain string tokens.")
    validated: list[str] = []
    for value in args:
        if not isinstance(value, str):
            raise ValueError("Each argv token must be a string.")
        if not 1 <= len(value) <= _MAX_ARGV_TOKEN_LENGTH:
            raise ValueError(f"Argument token must contain from 1 to {_MAX_ARGV_TOKEN_LENGTH} characters.")
        if _UNSAFE_ARGV_PATTERN.search(value) or "$(" in value:
            raise ValueError(f"Invalid argument token: {value[:40]!r}")
        validated.append(value)
    return validated


def _validate_ref(value: str) -> str:
    ref = str(value).strip()
    if not ref or ref.startswith("-") or len(ref) > 200 or _UNSAFE_REF_PATTERN.search(ref):
        raise ValueError(f"Invalid git ref: {ref[:40]!r}")
    return ref


def _clamp_timeout(timeout: int | None, *, default: int, cap: int = 1800) -> int:
    return max(10, min(cap, int(timeout or default)))


def _truncate(value: str, limit: int = MAX_COMMAND_OUTPUT) -> str:
    if len(value) <= limit:
        return value
    return "[output truncated]\n" + value[-limit:]


def _extract_python_tracebacks(text: str) -> list[dict[str, Any]]:
    lines = text.splitlines()
    found: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        if not _PYTHON_TRACEBACK_START.match(lines[index].strip()):
            index += 1
            continue
        cursor = index + 1
        last_frame: tuple[str, str, str | None] | None = None
        while cursor < len(lines):
            raw_line = lines[cursor]
            frame_match = _PYTHON_TRACEBACK_FRAME.match(raw_line)
            if frame_match:
                last_frame = frame_match.groups()
                cursor += 1
                continue
            if not raw_line.strip():
                cursor += 1
                continue
            if raw_line[:1].isspace():
                # Indented source-context line printed under a File frame - NOT the exception
                # summary. Regression guard: earlier code treated this as the summary and broke
                # out of the loop before reaching the real flush-left exception line below.
                cursor += 1
                continue
            exception_match = _PYTHON_TRACEBACK_EXCEPTION.match(raw_line.strip())
            if exception_match and last_frame is not None:
                file_value, line_no, function_name = last_frame
                exception_type, exception_message = exception_match.groups()
                found.append(
                    {
                        "file": file_value.strip(),
                        "line": int(line_no),
                        "function": (function_name or "").strip(),
                        "exception_type": exception_type.strip(),
                        "exception_message": exception_message.strip(),
                    }
                )
            break
        index = cursor + 1
    return found


def _parse_diagnostics(stdout: str, stderr: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    combined_text = stdout + "\n" + stderr

    for item in _extract_python_tracebacks(combined_text):
        diagnostic = {
            "file": item["file"],
            "line": item["line"],
            "column": 1,
            "severity": "error",
            "code": item["exception_type"],
            "message": item["exception_message"],
        }
        key = tuple(diagnostic.values())
        if key not in seen:
            seen.add(key)
            errors.append(diagnostic)

    patterns = [
        re.compile(r"^(.*)\((\d+),(\d+)\):\s*(error|warning)\s+([A-Za-z]+\d+):\s*(.*)$", re.I),
        re.compile(r"^(.*?):(\d+):(\d+)\s*-?\s*(error|warning)\s+([A-Za-z]+\d+):?\s*(.*)$", re.I),
        re.compile(r"^\s*[>❯]?\s*(.*?):(\d+):(\d+)\s*$"),
    ]
    eslint_line = re.compile(r"^\s*(\d+):(\d+)\s+(error|warning)\s+(.*?)\s{2,}([@\w/.-]+)?\s*$", re.I)
    current_file = ""

    for raw_line in combined_text.splitlines():
        line = raw_line.rstrip()
        if not line:
            continue
        if re.search(r"\.(?:ts|tsx|js|jsx|cs|py|go|rs|vue|svelte)$", line.strip()) and not re.search(r":\d+", line):
            current_file = line.strip()

        matched = False
        for index, pattern in enumerate(patterns):
            match = pattern.match(line)
            if not match:
                continue
            matched = True
            if index == 2:
                file_value, line_no, column = match.groups()
                item = {
                    "file": file_value.strip(),
                    "line": int(line_no),
                    "column": int(column),
                    "severity": "error",
                    "code": "",
                    "message": "Referenced failure location",
                }
                target = errors
            else:
                file_value, line_no, column, severity, code, message = match.groups()
                severity = "warning" if severity.lower() == "warning" else "error"
                item = {
                    "file": file_value.strip(),
                    "line": int(line_no),
                    "column": int(column),
                    "severity": severity,
                    "code": code.strip(),
                    "message": message.strip(),
                }
                target = warnings if severity == "warning" else errors
            key = tuple(item.values())
            if key not in seen:
                seen.add(key)
                target.append(item)
            break

        if matched:
            continue

        match = eslint_line.match(line)
        if match and current_file:
            line_no, column, severity, message, code = match.groups()
            severity = "warning" if severity.lower() == "warning" else "error"
            item = {
                "file": current_file,
                "line": int(line_no),
                "column": int(column),
                "severity": severity,
                "code": (code or "").strip(),
                "message": message.strip(),
            }
            key = tuple(item.values())
            if key not in seen:
                seen.add(key)
                (warnings if severity == "warning" else errors).append(item)

        if len(errors) + len(warnings) >= 100:
            break

    return errors[:100], warnings[:100]


def _discover_make_targets(path: Path) -> list[dict[str, str]]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    targets: list[dict[str, str]] = []
    seen: set[str] = set()
    for line in lines:
        match = _MAKE_TARGET.match(line)
        if not match:
            continue
        name = match.group(1)
        if name.startswith(".") or name in seen:
            continue
        seen.add(name)
        targets.append({"name": name, "source": path.name})
    return targets


def _discover_pyproject_scripts(path: Path) -> list[dict[str, str]]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    scripts: list[dict[str, str]] = []
    in_section = False
    for line in lines:
        stripped = line.strip()
        if _PYPROJECT_SCRIPT_SECTION.match(stripped):
            in_section = True
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_section = False
            continue
        if in_section:
            match = _PYPROJECT_SCRIPT_LINE.match(stripped)
            if match:
                scripts.append({"name": match.group(1), "command": match.group(2), "source": "pyproject.toml"})
    return scripts


def _iter_python_files(scan_dir: Path) -> list[Path]:
    found: list[Path] = []
    for current_root, directories, files in os.walk(scan_dir, followlinks=False):
        current = Path(current_root)
        directories[:] = [d for d in directories if d not in _IGNORED_PARTS and not (current / d).is_symlink()]
        for name in files:
            candidate = current / name
            if candidate.suffix.lower() in PYTHON_SUFFIXES:
                found.append(candidate)
    return sorted(found)


class ExecutionService:
    def __init__(self, config: BridgeConfig, consent: Consent) -> None:
        self.config = config
        self.consent = consent

    @staticmethod
    def _run(command: list[str], *, cwd: Path, timeout: int, env: dict[str, str] | None = None) -> dict[str, Any]:
        started = time.monotonic()
        try:
            completed = subprocess.run(
                command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, shell=False, env=env, check=False,
            )
            return {
                "exit_code": completed.returncode,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "stdout": _truncate(completed.stdout or ""),
                "stderr": _truncate(completed.stderr or ""),
                "success": completed.returncode == 0,
            }
        except FileNotFoundError as exc:
            return {
                "exit_code": None,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "stdout": "",
                "stderr": str(exc),
                "success": False,
            }
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout if isinstance(exc.stdout, str) else ""
            stderr = exc.stderr if isinstance(exc.stderr, str) else ""
            return {
                "exit_code": None,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "stdout": _truncate(stdout),
                "stderr": _truncate((stderr + "\nCommand timed out.").strip()),
                "success": False,
                "timed_out": True,
            }

    def _git_root(self, project_id: str) -> tuple[str, Path]:
        project = self.config.project(project_id)
        git = _which("git")
        result = self._run([git, "rev-parse", "--show-toplevel"], cwd=project.root, timeout=30)
        if not result["success"]:
            raise ValueError("No Git repository detected in project.")
        root = Path(result["stdout"].strip()).resolve()
        try:
            root.relative_to(project.root)
        except ValueError as exc:
            raise ValueError("Git repository root escapes the configured project.") from exc
        return project.project_id, root

    def python_run(self, project_id: str, target: str, *, args: list[str] | None = None, timeout: int | None = None) -> dict[str, Any]:
        project = self.config.project(project_id)
        target_path = resolve_project_path(project.root, target)
        if not target_path.is_file():
            raise FileNotFoundError(f"Python target not found: {target}")
        if target_path.suffix.lower() not in PYTHON_SUFFIXES:
            raise ValueError(f"python_run target must have one of these suffixes: {sorted(PYTHON_SUFFIXES)}.")
        safe_args = _validate_argv_tokens(args)
        python_executable = _resolve_python_executable(project)
        timeout_value = _clamp_timeout(timeout, default=300)
        result = self._run([python_executable, str(target_path), *safe_args], cwd=project.root, timeout=timeout_value)
        errors, warnings = _parse_diagnostics(result["stdout"], result["stderr"])
        return {
            "project": project.project_id,
            "task": "python_run",
            "target": target_path.relative_to(project.root).as_posix(),
            "args": safe_args,
            "errors": errors,
            "warnings": warnings,
            "summary": f"{'PASS' if result['success'] else 'FAIL'} exit_code={result['exit_code']} duration_ms={result['duration_ms']}",
            **result,
        }

    def python_compile(self, project_id: str, target: str | None = None, *, timeout: int | None = None) -> dict[str, Any]:
        project = self.config.project(project_id)
        target_path = resolve_project_path(project.root, target) if target else project.root
        if target_path.is_file():
            if target_path.suffix.lower() not in PYTHON_SUFFIXES:
                raise ValueError(f"python_compile target must have one of these suffixes: {sorted(PYTHON_SUFFIXES)}.")
            candidates = [target_path]
        elif target_path.is_dir():
            candidates = _iter_python_files(target_path)
        else:
            raise FileNotFoundError(f"python_compile target not found: {target}")
        if not candidates:
            raise ValueError("No Python files found to compile under target.")
        files = candidates[:500]
        python_executable = _resolve_python_executable(project)
        timeout_value = _clamp_timeout(timeout, default=120)
        result = self._run([python_executable, "-m", "py_compile", *(str(item) for item in files)], cwd=project.root, timeout=timeout_value)
        errors, warnings = _parse_diagnostics(result["stdout"], result["stderr"])
        return {
            "project": project.project_id,
            "task": "python_compile",
            "compile_scope": {"matched_files": len(candidates), "compiled_files": len(files), "truncated": len(candidates) > 500},
            "errors": errors,
            "warnings": warnings,
            "summary": f"{'PASS' if result['success'] else 'FAIL'} exit_code={result['exit_code']} duration_ms={result['duration_ms']}",
            **result,
        }

    def discover_project_commands(self, project_id: str, *, workspace: str | None = None) -> dict[str, Any]:
        project = self.config.project(project_id)
        scan_root = resolve_project_path(project.root, workspace) if workspace else project.root
        if not scan_root.is_dir():
            raise ValueError("workspace must be a directory inside the project.")

        commands: list[dict[str, Any]] = []

        package_json = scan_root / "package.json"
        if package_json.is_file():
            try:
                data = json.loads(package_json.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = {}
            for name, script in (data.get("scripts") or {}).items():
                if isinstance(name, str) and isinstance(script, str):
                    commands.append({"name": name, "command": script, "source": "package.json", "suggested_runner": ["npm", "run", name]})

        for makefile_name in ("Makefile", "makefile", "GNUmakefile"):
            makefile = scan_root / makefile_name
            if makefile.is_file():
                for make_target in _discover_make_targets(makefile):
                    commands.append({**make_target, "suggested_runner": ["make", make_target["name"]]})
                break

        justfile = scan_root / "justfile"
        if justfile.is_file():
            for just_target in _discover_make_targets(justfile):
                commands.append({**just_target, "source": "justfile", "suggested_runner": ["just", just_target["name"]]})

        pyproject = scan_root / "pyproject.toml"
        if pyproject.is_file():
            for script in _discover_pyproject_scripts(pyproject):
                commands.append({**script, "suggested_runner": None})

        script_files: list[str] = []
        scripts_dir = scan_root / "scripts"
        if scripts_dir.is_dir():
            for entry in sorted(scripts_dir.iterdir()):
                suffix = entry.suffix.lower()
                if not entry.is_file() or suffix not in _SCRIPT_SUFFIXES:
                    continue
                entry_relative = entry.relative_to(project.root).as_posix()
                script_files.append(entry_relative)
                if suffix in PYTHON_SUFFIXES:
                    commands.append(
                        {
                            "name": entry.stem,
                            "command": entry_relative,
                            "source": "scripts/",
                            "suggested_runner": ["python", entry_relative],
                            "runnable_via": {"task": "python_run", "target": entry_relative},
                        }
                    )
                else:
                    interpreter = _SCRIPT_INTERPRETERS.get(suffix)
                    commands.append(
                        {
                            "name": entry.stem,
                            "command": entry_relative,
                            "source": "scripts/",
                            "suggested_runner": [interpreter, entry_relative] if interpreter else None,
                            "runnable_via": {"executable": interpreter, "args": [entry_relative]} if interpreter else None,
                            "requires_command_allowlist": interpreter,
                        }
                    )

        return {
            "project": project.project_id,
            "scanned_root": scan_root.relative_to(project.root).as_posix() if scan_root != project.root else ".",
            "commands": commands,
            "script_files": script_files[:200],
        }

    def run_command(
        self,
        project_id: str,
        *,
        executable: str,
        args: list[str] | None = None,
        cwd: str | None = None,
        timeout: int | None = None,
        env_allowlist: list[str] | None = None,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        executable_name = str(executable).strip()
        if not executable_name:
            raise ValueError("executable is required.")
        if executable_name not in project.command_allowlist:
            configured = ", ".join(sorted(project.command_allowlist)) or "(none configured)"
            raise PermissionError(
                f"Executable {executable_name!r} is not in this project's command_allowlist. "
                f"Configured: {configured}. Add it to command_allowlist for this project."
            )
        resolved = _which(executable_name)

        cwd_path = resolve_project_path(project.root, cwd) if cwd else project.root
        if not cwd_path.is_dir():
            raise ValueError("cwd must be a directory inside the project.")

        safe_args = _validate_argv_tokens(args)
        timeout_value = _clamp_timeout(timeout, default=120)

        env = {"PATH": os.environ.get("PATH", "")}
        if os.name == "nt":
            for key in ("SYSTEMROOT", "TEMP", "TMP", "COMSPEC", "PATHEXT", "USERPROFILE"):
                if key in os.environ:
                    env[key] = os.environ[key]
        for name in list(env_allowlist or [])[:_COMMAND_ENV_ALLOWLIST_MAX]:
            name = str(name).strip()
            if name and name in os.environ:
                env[name] = os.environ[name]

        result = self._run([resolved, *safe_args], cwd=cwd_path, timeout=timeout_value, env=env)
        errors, warnings = _parse_diagnostics(result["stdout"], result["stderr"])
        return {
            "project": project.project_id,
            "executable": executable_name,
            "resolved_path": resolved,
            "cwd": cwd_path.relative_to(project.root).as_posix() if cwd_path != project.root else ".",
            "errors": errors,
            "warnings": warnings,
            "summary": f"{'PASS' if result['success'] else 'FAIL'} exit_code={result['exit_code']}",
            **result,
        }

    def dependency_inspect(
        self,
        project_id: str,
        *,
        ecosystem: str,
        dependency_operation: str,
        workspace: str | None = None,
        package: str | None = None,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        ecosystem = str(ecosystem).strip().lower()
        dependency_operation = str(dependency_operation).strip().lower()
        if ecosystem not in {"node", "python"}:
            raise ValueError("ecosystem must be 'node' or 'python'.")
        if dependency_operation not in {"tree", "outdated", "why"}:
            raise ValueError("dependency_operation must be one of: tree, outdated, why.")
        if dependency_operation == "why" and not package:
            raise ValueError("dependency_operation='why' requires package.")

        project = self.config.project(project_id)
        cwd = resolve_project_path(project.root, workspace) if workspace else project.root
        if not cwd.is_dir():
            raise ValueError("workspace must be a directory inside the project.")
        timeout_value = _clamp_timeout(timeout, default=120, cap=600)

        if ecosystem == "node":
            npm = _which("npm")
            if dependency_operation == "tree":
                command = [npm, "list", "--all"]
            elif dependency_operation == "outdated":
                command = [npm, "outdated"]
            else:
                command = [npm, "why", str(package)]
        else:
            python_executable = _resolve_python_executable(project)
            if dependency_operation == "tree":
                command = [python_executable, "-m", "pip", "list"]
            elif dependency_operation == "outdated":
                command = [python_executable, "-m", "pip", "list", "--outdated"]
            else:
                command = [python_executable, "-m", "pip", "show", str(package)]

        result = self._run(command, cwd=cwd, timeout=timeout_value)
        return {
            "project": project.project_id,
            "ecosystem": ecosystem,
            "dependency_operation": dependency_operation,
            "package": package or "",
            "cwd": cwd.relative_to(project.root).as_posix() if cwd != project.root else ".",
            **result,
        }

    def repeat_validation(
        self,
        project_id: str,
        target: str,
        *,
        args: list[str] | None = None,
        repeats: int = 10,
        fail_fast: bool = False,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        repeats = max(1, min(200, int(repeats)))
        runs: list[dict[str, Any]] = []
        passed = 0
        failed = 0
        first_failure: dict[str, Any] | None = None
        project_id_normalized = self.config.project(project_id).project_id

        for iteration in range(repeats):
            result = self.python_run(project_id, target, args=args, timeout=timeout)
            ok = bool(result.get("success"))
            runs.append({"iteration": iteration, "success": ok, "exit_code": result.get("exit_code"), "duration_ms": result.get("duration_ms")})
            if ok:
                passed += 1
            else:
                failed += 1
                if first_failure is None:
                    first_failure = {
                        "iteration": iteration,
                        "exit_code": result.get("exit_code"),
                        "stdout": result.get("stdout", ""),
                        "stderr": result.get("stderr", ""),
                    }
                if fail_fast:
                    break

        return {
            "project": project_id_normalized,
            "target": target,
            "requested_repeats": repeats,
            "executed": len(runs),
            "passed": passed,
            "failed": failed,
            "all_passed": failed == 0,
            "flaky": passed > 0 and failed > 0,
            "runs": runs,
            "first_failure": first_failure,
        }

    def command_behavior_diff(
        self,
        project_id: str,
        *,
        executable: str,
        args: list[str] | None = None,
        ref_a: str,
        ref_b: str = "HEAD",
        timeout: int | None = None,
    ) -> dict[str, Any]:
        project = self.config.project(project_id)
        executable_name = str(executable).strip()
        if executable_name not in project.command_allowlist:
            configured = ", ".join(sorted(project.command_allowlist)) or "(none configured)"
            raise PermissionError(f"Executable {executable_name!r} is not in this project's command_allowlist. Configured: {configured}.")
        resolved = _which(executable_name)

        _, git_root = self._git_root(project_id)
        git = _which("git")
        ref_a = _validate_ref(ref_a)
        ref_b = _validate_ref(ref_b)
        if ref_a == ref_b:
            raise ValueError("ref_a and ref_b must differ.")

        safe_args = _validate_argv_tokens(args)
        timeout_value = _clamp_timeout(timeout, default=300)

        def run_at(ref: str) -> dict[str, Any]:
            with tempfile.TemporaryDirectory(prefix="cgpt-bridge-behavior-") as scratch:
                worktree_path = Path(scratch) / "wt"
                add_result = self._run([git, "worktree", "add", "--detach", str(worktree_path), ref], cwd=git_root, timeout=180)
                if not add_result["success"]:
                    return {"ref": ref, "resolved": False, "error": add_result["stderr"].strip() or add_result["stdout"].strip()}
                try:
                    commit = self._run([git, "rev-parse", "--verify", ref], cwd=git_root, timeout=20)
                    run_result = self._run([resolved, *safe_args], cwd=worktree_path, timeout=timeout_value)
                    return {
                        "ref": ref,
                        "resolved": True,
                        "commit": commit["stdout"].strip() if commit["success"] else "",
                        "exit_code": run_result["exit_code"],
                        "success": run_result["success"],
                        "duration_ms": run_result["duration_ms"],
                        "stdout": run_result["stdout"],
                        "stderr": run_result["stderr"],
                        "timed_out": bool(run_result.get("timed_out")),
                    }
                finally:
                    self._run([git, "worktree", "remove", "--force", str(worktree_path)], cwd=git_root, timeout=60)

        result_a = run_at(ref_a)
        result_b = run_at(ref_b)
        return self._behavior_diff_response(project.project_id, executable=executable_name, args=safe_args, result_a=result_a, result_b=result_b, ref_a=ref_a, ref_b=ref_b)

    def python_behavior_diff(
        self,
        project_id: str,
        target: str,
        *,
        ref_a: str,
        ref_b: str = "HEAD",
        args: list[str] | None = None,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        project = self.config.project(project_id)
        target_path = resolve_project_path(project.root, target)
        if target_path.suffix.lower() not in PYTHON_SUFFIXES:
            raise ValueError(f"target must have one of these suffixes: {sorted(PYTHON_SUFFIXES)}.")

        _, git_root = self._git_root(project_id)
        try:
            relative_target = target_path.relative_to(git_root).as_posix()
        except ValueError as exc:
            raise ValueError("target is outside the detected Git repository.") from exc

        git = _which("git")
        ref_a = _validate_ref(ref_a)
        ref_b = _validate_ref(ref_b)
        if ref_a == ref_b:
            raise ValueError("ref_a and ref_b must differ.")

        safe_args = _validate_argv_tokens(args)
        timeout_value = _clamp_timeout(timeout, default=300)
        python_executable = _resolve_python_executable(project)

        def run_at(ref: str) -> dict[str, Any]:
            with tempfile.TemporaryDirectory(prefix="cgpt-bridge-behavior-") as scratch:
                worktree_path = Path(scratch) / "wt"
                add_result = self._run([git, "worktree", "add", "--detach", str(worktree_path), ref], cwd=git_root, timeout=180)
                if not add_result["success"]:
                    return {"ref": ref, "resolved": False, "target_exists": False, "error": add_result["stderr"].strip() or add_result["stdout"].strip()}
                try:
                    commit = self._run([git, "rev-parse", "--verify", ref], cwd=git_root, timeout=20)
                    target_at_ref = worktree_path / relative_target
                    if not target_at_ref.is_file():
                        return {
                            "ref": ref,
                            "resolved": True,
                            "commit": commit["stdout"].strip() if commit["success"] else "",
                            "target_exists": False,
                        }
                    run_result = self._run([python_executable, str(target_at_ref), *safe_args], cwd=worktree_path, timeout=timeout_value)
                    return {
                        "ref": ref,
                        "resolved": True,
                        "commit": commit["stdout"].strip() if commit["success"] else "",
                        "target_exists": True,
                        "exit_code": run_result["exit_code"],
                        "success": run_result["success"],
                        "duration_ms": run_result["duration_ms"],
                        "stdout": run_result["stdout"],
                        "stderr": run_result["stderr"],
                        "timed_out": bool(run_result.get("timed_out")),
                    }
                finally:
                    self._run([git, "worktree", "remove", "--force", str(worktree_path)], cwd=git_root, timeout=60)

        result_a = run_at(ref_a)
        result_b = run_at(ref_b)
        return self._behavior_diff_response(project.project_id, target=relative_target, args=safe_args, result_a=result_a, result_b=result_b, ref_a=ref_a, ref_b=ref_b, resolved_key="target_exists")

    @staticmethod
    def _behavior_diff_response(
        project_id: str,
        *,
        args: list[str],
        result_a: dict[str, Any],
        result_b: dict[str, Any],
        ref_a: str,
        ref_b: str,
        resolved_key: str = "resolved",
        executable: str | None = None,
        target: str | None = None,
    ) -> dict[str, Any]:
        both_ran = bool(result_a.get(resolved_key)) and bool(result_b.get(resolved_key))
        identical_stdout = both_ran and result_a["stdout"] == result_b["stdout"]
        identical_exit_code = both_ran and result_a["exit_code"] == result_b["exit_code"]

        stdout_diff = ""
        if both_ran and not identical_stdout:
            stdout_diff = _truncate(
                "".join(
                    difflib.unified_diff(
                        result_a["stdout"].splitlines(keepends=True),
                        result_b["stdout"].splitlines(keepends=True),
                        fromfile=f"{ref_a}:stdout",
                        tofile=f"{ref_b}:stdout",
                    )
                )
            )

        response: dict[str, Any] = {
            "project": project_id,
            "args": args,
            "ref_a": result_a,
            "ref_b": result_b,
            "identical_stdout": identical_stdout,
            "identical_exit_code": identical_exit_code,
            "identical": bool(identical_stdout and identical_exit_code),
            "stdout_diff": stdout_diff,
        }
        if executable is not None:
            response["executable"] = executable
        if target is not None:
            response["target"] = target
        return response
