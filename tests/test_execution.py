from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.execution import ExecutionService, _extract_python_tracebacks
from cgpt_bridge.safety import Consent


class ExecutionServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        config = BridgeConfig.initialize(Path(self.temp.name) / "config.json")
        config.add_project("demo", self.root, python_executable=sys.executable, command_allowlist=["git"])
        self.consent = Consent(Path(self.temp.name) / "state")
        self.execution = ExecutionService(config, self.consent)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_python_run_captures_structured_traceback_on_failure(self) -> None:
        (self.root / "crash.py").write_text(
            "def inner():\n"
            "    raise ValueError('boom')\n"
            "\n"
            "def outer():\n"
            "    inner()\n"
            "\n"
            "outer()\n",
            encoding="utf-8",
        )

        result = self.execution.python_run("demo", "crash.py")

        self.assertFalse(result["success"])
        self.assertEqual(1, len(result["errors"]))
        error = result["errors"][0]
        self.assertEqual("crash.py", Path(error["file"]).name)
        self.assertEqual("ValueError", error["code"])
        self.assertEqual("boom", error["message"])
        self.assertEqual("error", error["severity"])

    def test_python_run_succeeds_and_forwards_argv(self) -> None:
        (self.root / "echo_args.py").write_text(
            "import sys\nprint(' '.join(sys.argv[1:]))\n", encoding="utf-8"
        )

        result = self.execution.python_run("demo", "echo_args.py", args=["hello", "world"])

        self.assertTrue(result["success"])
        self.assertIn("hello world", result["stdout"])

    def test_python_run_rejects_non_python_target(self) -> None:
        (self.root / "notes.txt").write_text("hi\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "suffixes"):
            self.execution.python_run("demo", "notes.txt")

    def test_python_run_rejects_unsafe_argv_tokens(self) -> None:
        (self.root / "noop.py").write_text("pass\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid argument token"):
            self.execution.python_run("demo", "noop.py", args=["ok; rm -rf /"])

    def test_python_compile_reports_syntax_error_and_scans_directory(self) -> None:
        package = self.root / "pkg"
        package.mkdir()
        (package / "good.py").write_text("x = 1\n", encoding="utf-8")
        (package / "bad.py").write_text("def broken(:\n    pass\n", encoding="utf-8")

        result = self.execution.python_compile("demo", "pkg")

        self.assertFalse(result["success"])
        self.assertEqual(2, result["compile_scope"]["matched_files"])

    def test_discover_project_commands_includes_makefile_and_scripts_directory_entries(self) -> None:
        (self.root / "Makefile").write_text("build:\n\techo building\n\ntest:\n\techo testing\n", encoding="utf-8")
        scripts_dir = self.root / "scripts"
        scripts_dir.mkdir()
        (scripts_dir / "foo.sh").write_text("#!/bin/sh\necho foo\n", encoding="utf-8")
        (scripts_dir / "bar.py").write_text("print('bar')\n", encoding="utf-8")

        result = self.execution.discover_project_commands("demo")

        names_by_source = {(item["name"], item["source"]) for item in result["commands"]}
        self.assertIn(("build", "Makefile"), names_by_source)
        self.assertIn(("test", "Makefile"), names_by_source)
        # Regression: scripts/*.sh and scripts/*.py must appear in `commands`, not only `script_files`.
        self.assertIn(("foo", "scripts/"), names_by_source)
        self.assertIn(("bar", "scripts/"), names_by_source)
        self.assertIn("scripts/foo.sh", result["script_files"])
        self.assertIn("scripts/bar.py", result["script_files"])

        bar_command = next(item for item in result["commands"] if item["name"] == "bar")
        self.assertEqual({"task": "python_run", "target": "scripts/bar.py"}, bar_command["runnable_via"])
        foo_command = next(item for item in result["commands"] if item["name"] == "foo")
        self.assertEqual({"executable": "bash", "args": ["scripts/foo.sh"]}, foo_command["runnable_via"])

    def test_run_command_rejects_non_allowlisted_executable(self) -> None:
        self.consent.enable_writes()
        with self.assertRaisesRegex(PermissionError, "command_allowlist"):
            self.execution.run_command("demo", executable="not-allowed-tool", args=[])

    def test_run_command_requires_writes_consent(self) -> None:
        with self.assertRaisesRegex(PermissionError, "Writes disabled"):
            self.execution.run_command("demo", executable="git", args=["--version"])

    def test_run_command_runs_allowlisted_executable(self) -> None:
        self.consent.enable_writes()
        result = self.execution.run_command("demo", executable="git", args=["--version"])
        self.assertTrue(result["success"])
        self.assertIn("git version", result["stdout"])

    def test_repeat_validation_detects_flaky_and_stable_scripts(self) -> None:
        counter_file = self.root / "flaky_counter.txt"
        counter_file.write_text("0", encoding="utf-8")
        (self.root / "flaky.py").write_text(
            "from pathlib import Path\n"
            "counter_path = Path(__file__).with_name('flaky_counter.txt')\n"
            "count = int(counter_path.read_text())\n"
            "counter_path.write_text(str(count + 1))\n"
            "raise SystemExit(1 if count == 0 else 0)\n",
            encoding="utf-8",
        )
        (self.root / "stable.py").write_text("pass\n", encoding="utf-8")

        flaky_result = self.execution.repeat_validation("demo", "flaky.py", repeats=3)
        stable_result = self.execution.repeat_validation("demo", "stable.py", repeats=3)

        self.assertTrue(flaky_result["flaky"])
        self.assertEqual(1, flaky_result["failed"])
        self.assertEqual(2, flaky_result["passed"])
        self.assertFalse(stable_result["flaky"])
        self.assertTrue(stable_result["all_passed"])
        self.assertEqual(3, stable_result["executed"])

    def test_dependency_inspect_lists_python_packages(self) -> None:
        result = self.execution.dependency_inspect("demo", ecosystem="python", dependency_operation="tree")
        self.assertEqual("python", result["ecosystem"])
        self.assertEqual("tree", result["dependency_operation"])
        self.assertTrue(result["success"])

    def test_dependency_inspect_rejects_unknown_ecosystem(self) -> None:
        with self.assertRaisesRegex(ValueError, "ecosystem"):
            self.execution.dependency_inspect("demo", ecosystem="rust", dependency_operation="tree")


class BehaviorDiffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        (self.root / "greet.py").write_text("print('v1')\n", encoding="utf-8")
        subprocess.run(["git", "init", "--quiet"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "CGPT Bridge Test"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "greet.py"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "--quiet", "-m", "v1"], cwd=self.root, check=True)
        self.commit_v1 = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout.strip()
        (self.root / "greet.py").write_text("print('v2')\n", encoding="utf-8")
        subprocess.run(["git", "add", "greet.py"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "--quiet", "-m", "v2"], cwd=self.root, check=True)

        config = BridgeConfig.initialize(Path(self.temp.name) / "config.json")
        config.add_project("demo", self.root, python_executable=sys.executable, command_allowlist=["git"])
        self.consent = Consent(Path(self.temp.name) / "state")
        self.execution = ExecutionService(config, self.consent)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_python_behavior_diff_detects_stdout_change_between_refs(self) -> None:
        result = self.execution.python_behavior_diff("demo", "greet.py", ref_a=self.commit_v1, ref_b="HEAD")

        self.assertTrue(result["ref_a"]["target_exists"])
        self.assertTrue(result["ref_b"]["target_exists"])
        self.assertIn("v1", result["ref_a"]["stdout"])
        self.assertIn("v2", result["ref_b"]["stdout"])
        self.assertFalse(result["identical_stdout"])
        self.assertFalse(result["identical"])
        self.assertIn("v1", result["stdout_diff"])
        self.assertIn("v2", result["stdout_diff"])

    def test_command_behavior_diff_reports_identical_when_refs_agree(self) -> None:
        result = self.execution.command_behavior_diff(
            "demo", executable="git", args=["--version"], ref_a=self.commit_v1, ref_b="HEAD"
        )

        self.assertTrue(result["identical_stdout"])
        self.assertTrue(result["identical"])


class PythonTracebackExtractionTests(unittest.TestCase):
    def test_extracts_deepest_frame_across_multiple_indented_context_lines(self) -> None:
        # Regression test: a real Python traceback prints an indented source-context line
        # under EVERY "File ..." frame, and some of those context lines are themselves
        # multi-line/continuation-like. The historical bug treated the first indented line
        # after a frame as the exception summary and broke out of the parse loop early,
        # so it never reached the real flush-left "ExceptionType: message" line below.
        text = (
            "Traceback (most recent call last):\n"
            '  File "script.py", line 10, in <module>\n'
            "    result = compute()\n"
            '  File "script.py", line 6, in compute\n'
            "    return helper(1, 2)\n"
            "        # a further indented continuation-style context line\n"
            '  File "script.py", line 3, in helper\n'
            "    return a / b\n"
            "ZeroDivisionError: division by zero\n"
        )

        records = _extract_python_tracebacks(text)

        self.assertEqual(1, len(records))
        record = records[0]
        self.assertEqual("script.py", record["file"])
        self.assertEqual(3, record["line"])
        self.assertEqual("helper", record["function"])
        self.assertEqual("ZeroDivisionError", record["exception_type"])
        self.assertEqual("division by zero", record["exception_message"])

    def test_extracts_each_traceback_in_a_chained_exception(self) -> None:
        text = (
            "Traceback (most recent call last):\n"
            '  File "a.py", line 2, in <module>\n'
            "    raise ValueError('first')\n"
            "ValueError: first\n"
            "\n"
            "During handling of the above exception, another exception occurred:\n"
            "\n"
            "Traceback (most recent call last):\n"
            '  File "a.py", line 4, in <module>\n'
            "    raise RuntimeError('second')\n"
            "RuntimeError: second\n"
        )

        records = _extract_python_tracebacks(text)

        self.assertEqual(2, len(records))
        self.assertEqual("ValueError", records[0]["exception_type"])
        self.assertEqual("RuntimeError", records[1]["exception_type"])

    def test_no_traceback_returns_empty_list(self) -> None:
        self.assertEqual([], _extract_python_tracebacks("all good, no errors here\n"))


if __name__ == "__main__":
    unittest.main()
