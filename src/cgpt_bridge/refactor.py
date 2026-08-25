from __future__ import annotations

import ast
import hashlib
import io
import re
import tokenize
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent, atomic_write_text, backup_text_file, resolve_project_path, sha256_file
from cgpt_bridge.constants import MAX_TEXT_BYTES, _IGNORED_PARTS, _TEXT_SUFFIXES

MAX_RESULTS = 200
MAX_REPLACE_FILES = 20
MAX_SPLIT_SEGMENTS = 19
MAX_REFERENCE_FILES = 4000
PYTHON_SUFFIXES = {".py", ".pyi", ".pytxt"}
_HAS_UNPARSE = hasattr(ast, "unparse")
_WHITESPACE = re.compile(r"\s+")
_PY_SYMBOL = re.compile(r"^(?:async\s+def|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)")
_SELFTEST_HINT = re.compile(r"selftest|self_test|self-test", re.IGNORECASE)


def _normalize_line(line: str) -> str:
    return _WHITESPACE.sub(" ", line.strip())


def _detect_top_level_symbols(lines: list[str]) -> list[str]:
    symbols: list[str] = []
    for line in lines:
        if not line or line[0] in " \t":
            continue
        match = _PY_SYMBOL.match(line)
        if match:
            symbols.append(match.group(1))
    return symbols


def _unparse_safe(node: ast.AST) -> str | None:
    if not _HAS_UNPARSE:
        return None
    try:
        return ast.unparse(node)
    except Exception:
        return None


def _classify_ctx(ctx: ast.expr_context) -> str:
    if isinstance(ctx, ast.Store):
        return "write"
    if isinstance(ctx, ast.Del):
        return "delete"
    return "read"


class _SymbolVisitor(ast.NodeVisitor):
    def __init__(self, tail: str, qualifier: str | None) -> None:
        self.tail = tail
        self.qualifier = qualifier
        self.class_stack: list[str] = []
        self.matches: list[dict[str, Any]] = []

    def _in_qualifying_class(self) -> bool:
        return bool(self.class_stack) and self.class_stack[-1] == self.qualifier

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.class_stack.append(node.name)
        self.generic_visit(node)
        self.class_stack.pop()

    def _visit_def(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if node.name == self.tail and (self.qualifier is None or self._in_qualifying_class()):
            self.matches.append({"line": node.lineno, "col": node.col_offset + 1, "kind": "definition"})
        self.generic_visit(node)

    visit_FunctionDef = _visit_def
    visit_AsyncFunctionDef = _visit_def

    def visit_arg(self, node: ast.arg) -> None:
        if node.arg == self.tail and self.qualifier is None:
            self.matches.append({"line": node.lineno, "col": node.col_offset + 1, "kind": "parameter"})

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == self.tail and self.qualifier is None:
            self.matches.append({"line": node.lineno, "col": node.col_offset + 1, "kind": _classify_ctx(node.ctx)})

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr == self.tail:
            ok = True
            if self.qualifier is not None and _HAS_UNPARSE:
                text = _unparse_safe(node)
                ok = bool(text) and (text == f"{self.qualifier}.{self.tail}" or text.endswith(f".{self.qualifier}.{self.tail}"))
            if ok:
                self.matches.append({"line": node.lineno, "col": node.col_offset + 1, "kind": _classify_ctx(node.ctx)})
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if self.qualifier is None:
            for alias in node.names:
                if alias.name == self.tail or alias.asname == self.tail:
                    self.matches.append({"line": node.lineno, "col": node.col_offset + 1, "kind": "import"})

    def visit_Import(self, node: ast.Import) -> None:
        if self.qualifier is None:
            for alias in node.names:
                if alias.name.split(".")[-1] == self.tail or alias.asname == self.tail:
                    self.matches.append({"line": node.lineno, "col": node.col_offset + 1, "kind": "import"})


def _scan_tokens(source: str, tail: str) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    pattern = re.compile(r"\b" + re.escape(tail) + r"\b")
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type not in (tokenize.STRING, tokenize.COMMENT):
                continue
            if pattern.search(token.string):
                matches.append(
                    {
                        "line": token.start[0],
                        "col": token.start[1] + 1,
                        "kind": "comment" if token.type == tokenize.COMMENT else "string",
                        "context": token.line.strip()[:300],
                    }
                )
    except (tokenize.TokenError, IndentationError, SyntaxError, ValueError):
        pass
    return matches


def _is_test_like(relative_path_value: str, body: str) -> bool:
    name = Path(relative_path_value).name.lower()
    if "test" in name or "selftest" in name:
        return True
    return bool(_SELFTEST_HINT.search(body))


class RefactorService:
    def __init__(self, config: BridgeConfig, consent: Consent) -> None:
        self.config = config
        self.consent = consent

    def _iter_text_files(self, root: Path, prefix: str) -> Iterator[Path]:
        base = root if not prefix or prefix in {"", "."} else resolve_project_path(root, prefix)
        if not base.is_dir():
            raise ValueError("Prefix must be a directory inside the project.")
        for candidate in sorted(base.rglob("*")):
            if not candidate.is_file() or candidate.suffix.lower() not in _TEXT_SUFFIXES:
                continue
            if any(part in _IGNORED_PARTS for part in candidate.relative_to(root).parts):
                continue
            if candidate.stat().st_size > MAX_TEXT_BYTES:
                continue
            yield candidate

    def find_duplicate_blocks(
        self,
        project_id: str,
        *,
        prefix: str = "",
        min_lines: int = 6,
        min_chars: int = 60,
        max_occurrences: int = 40,
        limit: int = 30,
    ) -> dict[str, Any]:
        project = self.config.project(project_id)
        root = project.root
        min_lines = max(3, min(60, int(min_lines)))
        min_chars = max(20, min(4000, int(min_chars)))
        max_occurrences = max(2, min(200, int(max_occurrences)))
        limit = max(1, min(MAX_RESULTS, int(limit)))

        file_lines: dict[str, list[tuple[int, str]]] = {}
        window_hash: dict[str, list[str | None]] = {}
        scanned = 0
        skipped = 0

        for candidate in self._iter_text_files(root, prefix):
            scanned += 1
            try:
                body = candidate.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                skipped += 1
                continue
            relative = candidate.relative_to(root).as_posix()
            lines = [(number, _normalize_line(raw)) for number, raw in enumerate(body.splitlines(), start=1)]
            lines = [entry for entry in lines if entry[1]]
            file_lines[relative] = lines

            hashes: list[str | None] = []
            for index in range(max(0, len(lines) - min_lines + 1)):
                window = lines[index : index + min_lines]
                joined = "\n".join(text for _, text in window)
                hashes.append(hashlib.sha1(joined.encode("utf-8")).hexdigest() if len(joined) >= min_chars else None)
            window_hash[relative] = hashes

        buckets: dict[str, list[tuple[str, int]]] = {}
        for relative, hashes in window_hash.items():
            for index, digest in enumerate(hashes):
                if digest is not None:
                    buckets.setdefault(digest, []).append((relative, index))

        parent: dict[tuple[str, int], tuple[str, int]] = {}

        def find(node: tuple[str, int]) -> tuple[str, int]:
            while parent[node] != node:
                parent[node] = parent[parent[node]]
                node = parent[node]
            return node

        def union(a: tuple[str, int], b: tuple[str, int]) -> None:
            root_a, root_b = find(a), find(b)
            if root_a != root_b:
                parent[root_b] = root_a

        eligible_buckets = {digest: occurrences for digest, occurrences in buckets.items() if 2 <= len(occurrences) <= max_occurrences}
        seed_nodes: set[tuple[str, int]] = set()
        for occurrences in eligible_buckets.values():
            for node in occurrences:
                parent.setdefault(node, node)
                seed_nodes.add(node)

        for occurrences in eligible_buckets.values():
            for a_index in range(len(occurrences)):
                for b_index in range(a_index + 1, len(occurrences)):
                    file_a, i_a = occurrences[a_index]
                    file_b, i_b = occurrences[b_index]
                    next_a, next_b = (file_a, i_a + 1), (file_b, i_b + 1)
                    if next_a not in seed_nodes or next_b not in seed_nodes:
                        continue
                    hashes_a, hashes_b = window_hash[file_a], window_hash[file_b]
                    if hashes_a[i_a + 1] is not None and hashes_a[i_a + 1] == hashes_b[i_b + 1]:
                        union((file_a, i_a), (file_b, i_b))

        components: dict[tuple[str, int], dict[str, list[int]]] = {}
        for node in seed_nodes:
            component_root = find(node)
            file_name, index = node
            components.setdefault(component_root, {}).setdefault(file_name, []).append(index)

        clusters: list[dict[str, Any]] = []
        for members in components.values():
            occurrences: list[dict[str, Any]] = []
            max_span = 0
            for file_name, indexes in members.items():
                indexes.sort()
                run_start = indexes[0]
                previous = indexes[0]
                for current in indexes[1:] + [None]:
                    if current is not None and current == previous + 1:
                        previous = current
                        continue
                    # end_line must come from the absolute line number stored alongside each
                    # surviving (non-blank) entry in file_lines, not from filtered-index arithmetic:
                    # normalization drops blank lines, so filtered-list positions and original line
                    # numbers diverge once a duplicate block starts past line 1.
                    start_line = file_lines[file_name][run_start][0]
                    end_line = file_lines[file_name][previous + min_lines - 1][0]
                    block_lines = [text for _, text in file_lines[file_name][run_start : previous + min_lines]]
                    occurrences.append(
                        {
                            "path": file_name,
                            "start_line": start_line,
                            "end_line": end_line,
                            "preview": "\n".join(block_lines[:3]),
                        }
                    )
                    max_span = max(max_span, end_line - start_line + 1)
                    if current is not None:
                        run_start = previous = current
            if len(occurrences) >= 2:
                occurrences.sort(key=lambda item: (item["path"].lower(), item["start_line"]))
                clusters.append({"line_span": max_span, "occurrence_count": len(occurrences), "occurrences": occurrences})

        clusters.sort(key=lambda item: -(item["line_span"] * (item["occurrence_count"] - 1)))

        return {
            "project": project.project_id,
            "min_lines": min_lines,
            "min_chars": min_chars,
            "scanned_files": scanned,
            "skipped_files": skipped,
            "clusters": clusters[:limit],
            "returned": min(limit, len(clusters)),
            "total_clusters": len(clusters),
            "truncated": len(clusters) > limit,
        }

    def split_file(
        self,
        project_id: str,
        path: str,
        expected_sha256: str,
        segments: list[dict[str, Any]],
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        root = project.root
        source = resolve_project_path(root, path)
        if not source.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        if sha256_file(source) != str(expected_sha256):
            raise ValueError("expected_sha256 must match the current file before splitting it.")
        if not isinstance(segments, list) or not 1 <= len(segments) <= MAX_SPLIT_SEGMENTS:
            raise ValueError(f"split_file requires 1..{MAX_SPLIT_SEGMENTS} segments.")

        body = source.read_text(encoding="utf-8")
        newline = "\r\n" if "\r\n" in body else "\n"
        normalized = body.replace("\r\n", "\n")
        had_trailing_newline = normalized.endswith("\n")
        lines = normalized.splitlines()
        total_lines = len(lines)

        parsed_segments: list[tuple[int, int, Path, str]] = []
        seen_targets: set[str] = set()
        for index, segment in enumerate(segments):
            if not isinstance(segment, dict):
                raise ValueError(f"Segment {index} must be an object.")
            start_line = int(segment.get("start_line", 0))
            end_line = int(segment.get("end_line", 0))
            new_path_value = str(segment.get("new_path", "")).strip()
            if start_line < 1 or end_line < start_line or end_line > total_lines:
                raise ValueError(f"Segment {index} has an invalid line range for a {total_lines}-line file.")
            if not new_path_value:
                raise ValueError(f"Segment {index} is missing new_path.")
            if new_path_value in seen_targets:
                raise ValueError(f"Duplicate new_path: {new_path_value}")
            seen_targets.add(new_path_value)
            new_path = resolve_project_path(root, new_path_value)
            if new_path == source:
                raise ValueError("new_path must differ from the source file.")
            if new_path.exists():
                raise FileExistsError(f"Destination already exists: {new_path_value}")
            parsed_segments.append((start_line, end_line, new_path, new_path_value))

        parsed_segments.sort(key=lambda item: item[0])
        for previous, current in zip(parsed_segments, parsed_segments[1:]):
            if current[0] <= previous[1]:
                raise ValueError("Segments must not overlap.")

        manifest: list[dict[str, Any]] = []
        removed_ranges: list[tuple[int, int]] = []
        writes: list[tuple[Path, str]] = []
        for start_line, end_line, new_path, new_path_value in parsed_segments:
            segment_lines = lines[start_line - 1 : end_line]
            content = "\n".join(segment_lines) + "\n"
            writes.append((new_path, content))
            manifest.append(
                {
                    "new_path": new_path_value,
                    "start_line": start_line,
                    "end_line": end_line,
                    "line_count": len(segment_lines),
                    "symbols": _detect_top_level_symbols(segment_lines),
                }
            )
            removed_ranges.append((start_line, end_line))

        keep_lines: list[str] = []
        cursor = 0
        for start_line, end_line in removed_ranges:
            keep_lines.extend(lines[cursor : start_line - 1])
            cursor = end_line
        keep_lines.extend(lines[cursor:])

        remainder = "\n".join(keep_lines)
        if had_trailing_newline and keep_lines:
            remainder += "\n"
        if newline == "\r\n":
            remainder = remainder.replace("\n", "\r\n")

        for new_path, content in writes:
            atomic_write_text(new_path, content)

        source_backup_path = backup_text_file(self.consent.state_root, project.project_id, root, source)
        atomic_write_text(source, remainder)

        return {
            "project": project.project_id,
            "source_path": source.relative_to(root).as_posix(),
            "source_sha256": sha256_file(source),
            "source_backup_path": source_backup_path,
            "remainder_lines": len(keep_lines),
            "segments": manifest,
        }

    def project_replace(
        self,
        project_id: str,
        find_text: str,
        replace_text: str,
        *,
        regex: bool = False,
        case_sensitive: bool = True,
        prefix: str = "",
        limit: int = 50,
        apply: bool = False,
    ) -> dict[str, Any]:
        project = self.config.project(project_id)
        root = project.root
        find_text = str(find_text)
        if not find_text:
            raise ValueError("find_text must not be empty.")
        limit = max(1, min(MAX_RESULTS, int(limit)))

        flags = re.MULTILINE | (0 if case_sensitive else re.IGNORECASE)
        try:
            pattern = re.compile(find_text if regex else re.escape(find_text), flags)
        except re.error as exc:
            raise ValueError(f"Invalid regular expression: {exc}") from exc

        matched: list[tuple[str, Path, str, int]] = []
        scanned = 0
        for candidate in self._iter_text_files(root, prefix):
            scanned += 1
            try:
                body = candidate.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            count = len(pattern.findall(body))
            if count:
                matched.append((candidate.relative_to(root).as_posix(), candidate, body, count))

        matched.sort(key=lambda item: item[0].lower())

        def line_preview(body: str, position: int) -> tuple[int, str]:
            line_start = body.rfind("\n", 0, position) + 1
            line_end = body.find("\n", position)
            line_end = len(body) if line_end == -1 else line_end
            line_number = body.count("\n", 0, line_start) + 1
            return line_number, body[line_start:line_end].strip()[:300]

        preview_entries: list[dict[str, Any]] = []
        for relative, _, body, count in matched[:limit]:
            samples = []
            for match in list(pattern.finditer(body))[:5]:
                line_number, text = line_preview(body, match.start())
                samples.append({"line": line_number, "text": text})
            preview_entries.append({"path": relative, "match_count": count, "sample_lines": samples})

        result: dict[str, Any] = {
            "project": project.project_id,
            "find_text": find_text,
            "replace_text": replace_text,
            "regex": regex,
            "case_sensitive": case_sensitive,
            "scanned_files": scanned,
            "matched_files": [{"path": relative, "match_count": count} for relative, _, _, count in matched],
            "preview": preview_entries,
            "returned": min(limit, len(matched)),
            "total_matched_files": len(matched),
            "truncated": len(matched) > limit,
            "applied": False,
        }

        if not apply:
            return result

        self.consent.require_writes()
        if not matched:
            raise ValueError("No files matched find_text; nothing to apply.")
        if len(matched) > MAX_REPLACE_FILES:
            raise ValueError(f"Replacement matches {len(matched)} files; narrow with prefix before applying (limit {MAX_REPLACE_FILES}).")

        applied_files: list[dict[str, Any]] = []
        for relative, candidate, body, _ in matched:
            new_body = pattern.sub(replace_text, body)
            backup_path = backup_text_file(self.consent.state_root, project.project_id, root, candidate)
            atomic_write_text(candidate, new_body)
            applied_files.append({"path": relative, "sha256": sha256_file(candidate), "backup_path": backup_path})

        result["applied"] = True
        result["applied_files"] = applied_files
        return result

    def find_python_references(
        self,
        project_id: str,
        symbol: str,
        *,
        prefix: str = "",
        include_text_mentions: bool = True,
        limit: int = 200,
    ) -> dict[str, Any]:
        project = self.config.project(project_id)
        root = project.root
        symbol = str(symbol).strip()
        if "." in symbol:
            qualifier, tail = symbol.rsplit(".", 1)
        else:
            qualifier, tail = None, symbol
        if not tail or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", tail):
            raise ValueError("symbol must be a plain identifier or a dotted attribute path ending in one, e.g. 'Foo.bar'.")

        limit = max(1, min(MAX_RESULTS, int(limit)))
        scanned = 0
        parsed = 0
        parse_errors: list[str] = []
        entries: list[dict[str, Any]] = []

        for candidate in self._iter_text_files(root, prefix):
            if candidate.suffix.lower() not in PYTHON_SUFFIXES:
                continue
            scanned += 1
            if scanned > MAX_REFERENCE_FILES:
                scanned -= 1
                break
            try:
                body = candidate.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            relative = candidate.relative_to(root).as_posix()

            file_matches: list[dict[str, Any]] = []
            try:
                tree = ast.parse(body, filename=relative)
            except SyntaxError:
                parse_errors.append(relative)
            else:
                parsed += 1
                visitor = _SymbolVisitor(tail, qualifier)
                visitor.visit(tree)
                file_matches.extend(visitor.matches)

            lines = body.splitlines()
            for match in file_matches:
                match["context"] = lines[match["line"] - 1].strip()[:300] if 1 <= match["line"] <= len(lines) else ""

            if include_text_mentions:
                code_lines = {match["line"] for match in file_matches}
                for match in _scan_tokens(body, tail):
                    if match["line"] not in code_lines:
                        file_matches.append(match)

            for match in file_matches:
                entries.append({"path": relative, **match})

        entries.sort(key=lambda item: (item["path"].lower(), item["line"]))
        counts_by_kind: dict[str, int] = {}
        for item in entries:
            counts_by_kind[item["kind"]] = counts_by_kind.get(item["kind"], 0) + 1

        return {
            "project": project.project_id,
            "symbol": symbol,
            "qualifier_checked": qualifier is not None and _HAS_UNPARSE,
            "scanned_files": scanned,
            "parsed_files": parsed,
            "parse_errors": parse_errors[:50],
            "counts_by_kind": counts_by_kind,
            "references": entries[:limit],
            "returned": min(limit, len(entries)),
            "total_references": len(entries),
            "truncated": len(entries) > limit,
        }

    def find_related_tests(
        self,
        project_id: str,
        *,
        symbols: list[Any] | None = None,
        changed_files: list[Any] | None = None,
        prefix: str = "",
        limit_per_symbol: int = 50,
    ) -> dict[str, Any]:
        symbols = [str(item).strip() for item in (symbols or []) if str(item).strip()]
        changed_files = [str(item).strip() for item in (changed_files or []) if str(item).strip()]
        if not symbols and not changed_files:
            raise ValueError("Provide at least one of symbols or changed_files.")

        project = self.config.project(project_id)
        root = project.root
        matched: dict[str, dict[str, Any]] = {}

        def record(path_value: str, reason: str, symbol: str | None) -> None:
            entry = matched.setdefault(path_value, {"path": path_value, "reasons": set(), "matched_symbols": set()})
            entry["reasons"].add(reason)
            if symbol:
                entry["matched_symbols"].add(symbol)

        for symbol in symbols:
            result = self.find_python_references(project_id, symbol, prefix=prefix, include_text_mentions=False, limit=limit_per_symbol)
            for reference_path in {reference["path"] for reference in result["references"]}:
                try:
                    reference_file = resolve_project_path(root, reference_path)
                    body = reference_file.read_text(encoding="utf-8")
                except (ValueError, OSError, UnicodeDecodeError):
                    continue
                if _is_test_like(reference_path, body):
                    record(reference_path, "references_symbol", symbol)

        if changed_files:
            stems = {Path(item).stem.lower() for item in changed_files if Path(item).stem}
            for candidate in self._iter_text_files(root, prefix):
                if candidate.suffix.lower() not in PYTHON_SUFFIXES:
                    continue
                name = candidate.name.lower()
                if "test" not in name and "selftest" not in name:
                    continue
                if any(stem and stem in name for stem in stems):
                    record(candidate.relative_to(root).as_posix(), "name_matches_changed_file", None)

        tests = [
            {"path": entry["path"], "reasons": sorted(entry["reasons"]), "matched_symbols": sorted(entry["matched_symbols"])}
            for entry in matched.values()
        ]
        tests.sort(key=lambda item: item["path"].lower())

        return {
            "project": project.project_id,
            "symbols": symbols,
            "changed_files": changed_files,
            "tests": tests,
            "total": len(tests),
        }
