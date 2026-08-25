from __future__ import annotations

import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from cgpt_bridge.services import BridgeServices


class BridgeHttpServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], services: BridgeServices, token: str) -> None:
        self.services = services
        self.token = token
        super().__init__(address, _Handler)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, _format: str, *_args: Any) -> None:
        pass

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        return hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {self.server.token}")

    def do_GET(self) -> None:
        if self.path == "/health":
            self._json(200, {"ok": True, "service": "CGPT Bridge"})
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._authorized():
            self._json(401, {"error": "Unauthorized"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 6_000_000:
                raise ValueError("Invalid body size.")
            body = json.loads(self.rfile.read(size).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object.")
            services = self.server.services
            operation = body.get("operation")
            project = body.get("project", "")
            path = body.get("path", "")
            if self.path == "/bridge/read" and operation == "projects":
                result = services.projects()
            elif self.path == "/bridge/read" and operation == "tree":
                result = services.tree(project, path or ".", max_depth=body.get("max_depth", 6), limit=body.get("limit", 800))
            elif self.path == "/bridge/read" and operation == "read":
                result = services.read(project, path, body.get("start_line", 1), body.get("end_line", 400))
            elif self.path == "/bridge/read" and operation == "search":
                result = services.search(project, body.get("query", ""), path or ".", mode=body.get("search_mode", "content"), max_matches_per_file=body.get("max_matches_per_file", 1), cursor=body.get("cursor", 0), limit=body.get("limit", 200))
            elif self.path == "/bridge/read" and operation == "metadata":
                result = services.metadata(project, path)
            elif self.path == "/bridge/read" and operation == "read_many":
                result = services.read_many(project, body.get("requests", []))
            elif self.path == "/bridge/read" and operation == "batch_metadata":
                result = services.batch_metadata(project, body.get("paths", []))
            elif self.path == "/bridge/read" and operation == "find_duplicate_blocks":
                result = services.refactor.find_duplicate_blocks(project, prefix=body.get("prefix", ""), min_lines=body.get("min_lines", 6), min_chars=body.get("min_chars", 60), max_occurrences=body.get("max_occurrences", 40), limit=body.get("limit", 30))
            elif self.path == "/bridge/read" and operation == "find_python_references":
                result = services.refactor.find_python_references(project, body.get("symbol", ""), prefix=body.get("prefix", ""), include_text_mentions=body.get("include_text_mentions", True), limit=body.get("limit", 200))
            elif self.path == "/bridge/read" and operation == "find_related_tests":
                result = services.refactor.find_related_tests(project, symbols=body.get("symbols"), changed_files=body.get("changed_files"), prefix=body.get("prefix", ""), limit_per_symbol=body.get("limit_per_symbol", 50))
            elif self.path == "/bridge/edit" and operation == "create":
                result = services.create(project, path, body.get("content", ""))
            elif self.path == "/bridge/edit" and operation == "write":
                result = services.write(project, path, body.get("content", ""), body.get("expected_sha256"))
            elif self.path == "/bridge/edit" and operation == "replace":
                result = services.replace(project, path, body.get("old", ""), body.get("new", ""), expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/edit" and operation == "patch":
                result = services.patch(project, path, body.get("start_line"), body.get("end_line"), body.get("replacement", ""), expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/edit" and operation == "delete":
                result = services.delete(project, path, expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/edit" and operation == "apply_patch":
                result = services.apply_unified_patch(project, path, body.get("patch", ""), expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/edit" and operation == "trash_tree":
                result = services.trash_tree(project, path, require_untracked=body.get("require_untracked", True))
            elif self.path == "/bridge/edit" and operation == "split_file":
                result = services.refactor.split_file(project, path, body.get("expected_sha256", ""), body.get("segments", []))
            elif self.path == "/bridge/edit" and operation == "project_replace":
                result = services.refactor.project_replace(project, body.get("find_text", ""), body.get("replace_text", ""), regex=body.get("regex", False), case_sensitive=body.get("case_sensitive", True), prefix=body.get("prefix", ""), limit=body.get("limit", 50), apply=body.get("apply", False))
            elif self.path == "/bridge/edit" and operation == "transaction":
                result = services.transactions.apply_transaction(project, operations=body.get("operations", []))
            elif self.path == "/bridge/edit" and operation == "preview_transaction":
                result = services.transactions.preview_transaction(project, operations=body.get("operations", []))
            elif self.path == "/bridge/asset" and operation == "metadata":
                result = services.asset_metadata(project, path)
            elif self.path == "/bridge/asset" and operation == "create_binary":
                result = services.assets.create_binary(project, path, body.get("base64_content", ""), body.get("mime_type", ""))
            elif self.path == "/bridge/asset" and operation == "write_binary":
                result = services.assets.write_binary(project, path, body.get("base64_content", ""), body.get("mime_type", ""), expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/asset" and operation == "import":
                result = services.assets.import_staged(project, body.get("source_name", ""), path, expected_sha256=body.get("expected_sha256"))
            elif self.path == "/bridge/asset" and operation == "image_inspect":
                result = services.assets.inspect_image(project, path)
            elif self.path == "/bridge/asset" and operation == "validate":
                result = services.assets.validate(project, path, expected_width=body.get("expected_width"), expected_height=body.get("expected_height"), require_alpha=body.get("require_alpha"))
            elif self.path == "/bridge/asset" and operation == "delete":
                result = services.assets.delete(project, path, expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/git" and operation == "status":
                result = services.git_status(project)
            elif self.path == "/bridge/git" and operation == "diff":
                result = services.git.diff(project)
            elif self.path == "/bridge/git" and operation == "branches":
                result = services.git.branches(project)
            elif self.path == "/bridge/git" and operation == "log":
                result = services.git.log(project, body.get("limit", 20))
            elif self.path == "/bridge/git" and operation == "worktrees":
                result = services.git.worktrees(project)
            elif self.path == "/bridge/git" and operation == "stage":
                result = services.git.stage(project, body.get("paths", []))
            elif self.path == "/bridge/git" and operation == "commit":
                result = services.git.commit(project, body.get("message", ""))
            elif self.path == "/bridge/git" and operation == "unstage":
                result = services.git.unstage(project, body.get("paths"), all_changes=body.get("all_changes", False), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "create_branch":
                result = services.git.create_branch(project, body.get("branch", ""), start_point=body.get("start_point"), switch=body.get("switch", False))
            elif self.path == "/bridge/git" and operation == "switch_branch":
                result = services.git.switch_branch(project, body.get("branch", ""), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "delete_branch":
                result = services.git.delete_branch(project, body.get("branch", ""), force=body.get("force", False), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "delete_merged_branches":
                result = services.git.delete_merged_branches(project, into=body.get("into", "HEAD"), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "merge_branch":
                result = services.git.merge_branch(project, body.get("source_branch", ""), mode=body.get("merge_mode", "default"), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "abort_merge":
                result = services.git.abort_merge(project)
            elif self.path == "/bridge/git" and operation == "fast_forward_branch":
                result = services.git.fast_forward_branch(project, body.get("branch", ""), body.get("to_ref", ""), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "list_conflicts":
                result = services.git.list_conflicts(project)
            elif self.path == "/bridge/git" and operation == "checkout_ours":
                result = services.git.checkout_ours(project, path, expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "checkout_theirs":
                result = services.git.checkout_theirs(project, path, expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "resolve_delete_modify":
                result = services.git.resolve_delete_modify(project, path, body.get("choice", ""), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "stash_list":
                result = services.git.stash_list(project)
            elif self.path == "/bridge/git" and operation == "stash_push":
                result = services.git.stash_push(project, message=body.get("message", "CGPT Bridge stash"), include_untracked=body.get("include_untracked", True), paths=body.get("paths"))
            elif self.path == "/bridge/git" and operation == "stash_show":
                result = services.git.stash_show(project, stash_index=body.get("stash_index", 0))
            elif self.path == "/bridge/git" and operation == "stash_drop":
                result = services.git.stash_drop(project, stash_index=body.get("stash_index", 0))
            elif self.path == "/bridge/git" and operation == "stash_apply":
                result = services.git.stash_apply(project, stash_index=body.get("stash_index", 0), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "stash_pop":
                result = services.git.stash_pop(project, stash_index=body.get("stash_index", 0), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "stash_branch":
                result = services.git.stash_branch(project, body.get("branch", ""), stash_index=body.get("stash_index", 0), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "cherry_pick":
                result = services.git.cherry_pick(project, body.get("commits", ""), expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "cherry_pick_abort":
                result = services.git.cherry_pick_abort(project)
            elif self.path == "/bridge/git" and operation == "cherry_pick_continue":
                result = services.git.cherry_pick_continue(project)
            elif self.path == "/bridge/git" and operation == "identity":
                result = services.git.identity(project)
            elif self.path == "/bridge/git" and operation == "set_identity":
                result = services.git.set_identity(project, body.get("user_name", ""), body.get("user_email", ""))
            elif self.path == "/bridge/git" and operation == "restore_path":
                result = services.git.restore_path(project, body.get("source_ref", ""), path, expected_branch=body.get("expected_branch"))
            elif self.path == "/bridge/git" and operation == "read_at_ref":
                result = services.git.read_at_ref(project, body.get("ref", ""), path, max_chars=body.get("max_chars", 60_000))
            elif self.path == "/bridge/git" and operation == "show_commit":
                result = services.git.show_commit(project, body.get("commit", ""))
            elif self.path == "/bridge/git" and operation == "changed_files":
                result = services.git.changed_files(project, body.get("commit", ""))
            elif self.path == "/bridge/git" and operation == "diff_refs":
                result = services.git.diff_refs(project, body.get("ref_a", ""), body.get("ref_b", ""), path=path or None)
            elif self.path == "/bridge/git" and operation == "merge_base":
                result = services.git.merge_base(project, body.get("ref_a", ""), body.get("ref_b", ""))
            elif self.path == "/bridge/git" and operation == "is_ancestor":
                result = services.git.is_ancestor(project, body.get("ancestor", ""), body.get("descendant", ""))
            elif self.path == "/bridge/git" and operation == "ahead_behind":
                result = services.git.ahead_behind(project, body.get("ref_a", ""), body.get("ref_b", ""))
            elif self.path == "/bridge/git" and operation == "worktree_add":
                result = services.git.worktree_add(project, path, branch=body.get("branch"), create_branch=body.get("new_worktree_branch"), start_point=body.get("start_point"))
            elif self.path == "/bridge/git" and operation == "worktree_remove":
                result = services.git.worktree_remove(project, path, force=body.get("force", False))
            elif self.path == "/bridge/git" and operation == "worktree_prune":
                result = services.git.worktree_prune(project)
            elif self.path == "/bridge/validate" and operation == "run":
                result = services.validate(project, body.get("task", ""))
            elif self.path == "/bridge/validate" and operation == "python_run":
                services.consent.require_writes()
                result = services.execution.python_run(project, body.get("target", ""), args=body.get("args"), timeout=body.get("timeout"))
            elif self.path == "/bridge/validate" and operation == "python_compile":
                result = services.execution.python_compile(project, body.get("target"), timeout=body.get("timeout"))
            elif self.path == "/bridge/validate" and operation == "discover_commands":
                result = services.execution.discover_project_commands(project, workspace=body.get("workspace"))
            elif self.path == "/bridge/validate" and operation == "run_command":
                result = services.execution.run_command(project, executable=body.get("executable", ""), args=body.get("args"), cwd=body.get("cwd"), timeout=body.get("timeout"), env_allowlist=body.get("env_allowlist"))
            elif self.path == "/bridge/validate" and operation == "dependency_inspect":
                result = services.execution.dependency_inspect(project, ecosystem=body.get("ecosystem", ""), dependency_operation=body.get("dependency_operation", ""), workspace=body.get("workspace"), package=body.get("package"), timeout=body.get("timeout"))
            elif self.path == "/bridge/validate" and operation == "repeat_validation":
                services.consent.require_writes()
                result = services.execution.repeat_validation(project, body.get("target", ""), args=body.get("args"), repeats=body.get("repeats", 10), fail_fast=body.get("fail_fast", False), timeout=body.get("timeout"))
            elif self.path == "/bridge/validate" and operation == "command_behavior_diff":
                services.consent.require_writes()
                result = services.execution.command_behavior_diff(project, executable=body.get("executable", ""), args=body.get("args"), ref_a=body.get("ref_a", ""), ref_b=body.get("ref_b", "HEAD"), timeout=body.get("timeout"))
            elif self.path == "/bridge/validate" and operation == "python_behavior_diff":
                services.consent.require_writes()
                result = services.execution.python_behavior_diff(project, body.get("target", ""), ref_a=body.get("ref_a", ""), ref_b=body.get("ref_b", "HEAD"), args=body.get("args"), timeout=body.get("timeout"))
            elif self.path == "/bridge/admin" and operation == "status":
                result = services.admin_status()
            elif self.path == "/bridge/admin" and operation == "audit":
                result = services.admin_audit(body.get("limit", 50))
            elif self.path == "/bridge/admin" and operation == "backups":
                result = services.admin_backups(body.get("limit", 50))
            elif self.path == "/bridge/admin" and operation == "consent":
                result = services.admin_consent()
            else:
                raise ValueError("Unsupported facade operation.")
            services.audit_log.append("api_operation", str(project), {"route": self.path, "operation": operation})
            self._json(200, result)
        except (ValueError, PermissionError, FileNotFoundError, FileExistsError) as exc:
            self._json(400 if not isinstance(exc, PermissionError) else 423, {"error": str(exc)})
            return
