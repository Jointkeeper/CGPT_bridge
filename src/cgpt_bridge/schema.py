from __future__ import annotations

from typing import Any

from cgpt_bridge import __version__


_ACTIONS = {
    "/bridge/read": (
        "bridgeRead",
        "Read approved project files, metadata, and run read-only code analysis.",
        ["projects", "tree", "read", "search", "metadata", "read_many", "batch_metadata", "find_duplicate_blocks", "find_python_references", "find_related_tests"],
    ),
    "/bridge/edit": (
        "bridgeEdit",
        "Create, update, patch, split, project-wide replace, or trash approved project text files, including atomic multi-file transactions.",
        ["create", "write", "replace", "patch", "delete", "apply_patch", "trash_tree", "split_file", "project_replace", "transaction", "preview_transaction"],
    ),
    "/bridge/asset": (
        "bridgeAsset",
        "Safely create, import, inspect, validate, or trash binary assets.",
        ["create_binary", "write_binary", "import", "metadata", "image_inspect", "validate", "delete"],
    ),
    "/bridge/validate": (
        "bridgeValidate",
        "Run a named validation task, execute or compile Python, discover and run project commands, and diff behavior across Git refs.",
        ["run", "python_run", "python_compile", "discover_commands", "run_command", "dependency_inspect", "repeat_validation", "command_behavior_diff", "python_behavior_diff"],
    ),
    "/bridge/git": (
        "bridgeGit",
        "Read Git state, or stage, commit, branch, merge, stash, and manage worktrees for the project.",
        [
            "status", "diff", "branches", "log", "worktrees", "stage", "commit",
            "unstage", "create_branch", "switch_branch", "delete_branch", "delete_merged_branches",
            "merge_branch", "abort_merge", "fast_forward_branch", "list_conflicts",
            "checkout_ours", "checkout_theirs", "resolve_delete_modify",
            "stash_list", "stash_push", "stash_show", "stash_drop", "stash_apply", "stash_pop", "stash_branch",
            "cherry_pick", "cherry_pick_abort", "cherry_pick_continue",
            "identity", "set_identity",
            "restore_path", "read_at_ref", "show_commit", "changed_files", "diff_refs",
            "merge_base", "is_ancestor", "ahead_behind",
            "worktree_add", "worktree_remove", "worktree_prune",
        ],
    ),
    "/bridge/admin": ("bridgeAdmin", "Read bridge status, consent, audit, and backups.", ["status", "audit", "backups", "consent"]),
}

_FIELDS: dict[str, Any] = {
    "operation": {"type": "string"},
    "project": {"type": "string"},
    "path": {"type": "string"},
    "paths": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 200},
    "message": {"type": "string", "minLength": 1, "maxLength": 200},
    "content": {"type": "string", "maxLength": 1048576},
    "base64_content": {"type": "string", "maxLength": 11184812},
    "mime_type": {"type": "string", "enum": ["image/png", "application/octet-stream"]},
    "source_name": {"type": "string"},
    "expected_width": {"type": "integer", "minimum": 1},
    "expected_height": {"type": "integer", "minimum": 1},
    "require_alpha": {"type": "boolean"},
    "task": {"type": "string"},
    "query": {"type": "string", "maxLength": 200},
    "old": {"type": "string"},
    "new": {"type": "string"},
    "replacement": {"type": "string"},
    "expected_sha256": {"type": "string"},
    "start_line": {"type": "integer", "minimum": 1},
    "end_line": {"type": "integer", "minimum": 1},
    "max_depth": {"type": "integer", "minimum": 0, "maximum": 12},
    "limit": {"type": "integer", "minimum": 1, "maximum": 800},
    # --- read facade additions ---
    "requests": {"type": "array", "items": {"type": "object"}, "maxItems": 200},
    "search_mode": {"type": "string", "enum": ["content", "files", "count"]},
    "max_matches_per_file": {"type": "integer", "minimum": 1, "maximum": 20},
    "cursor": {"type": "integer", "minimum": 0},
    "min_lines": {"type": "integer", "minimum": 2},
    "min_chars": {"type": "integer", "minimum": 1},
    "max_occurrences": {"type": "integer", "minimum": 1},
    "prefix": {"type": "string"},
    "symbol": {"type": "string"},
    "include_text_mentions": {"type": "boolean"},
    "symbols": {"type": "array", "items": {"type": "string"}, "maxItems": 100},
    "changed_files": {"type": "array", "items": {"type": "string"}, "maxItems": 100},
    "limit_per_symbol": {"type": "integer", "minimum": 1, "maximum": 200},
    # --- edit facade additions ---
    "patch": {"type": "string", "maxLength": 1048576},
    "require_untracked": {"type": "boolean"},
    "segments": {"type": "array", "items": {"type": "object"}, "maxItems": 20},
    "find_text": {"type": "string"},
    "replace_text": {"type": "string"},
    "regex": {"type": "boolean"},
    "case_sensitive": {"type": "boolean"},
    "apply": {"type": "boolean"},
    "operations": {"type": "array", "items": {"type": "object"}, "maxItems": 50},
    # --- validate/execution facade additions ---
    "target": {"type": "string"},
    "args": {"type": "array", "items": {"type": "string"}, "maxItems": 50},
    "timeout": {"type": "integer", "minimum": 1, "maximum": 600},
    "workspace": {"type": "string"},
    "executable": {"type": "string"},
    "cwd": {"type": "string"},
    "env_allowlist": {"type": "array", "items": {"type": "string"}, "maxItems": 50},
    "ecosystem": {"type": "string", "enum": ["python", "node"]},
    "dependency_operation": {"type": "string"},
    "package": {"type": "string"},
    "repeats": {"type": "integer", "minimum": 1, "maximum": 100},
    "fail_fast": {"type": "boolean"},
    "ref_a": {"type": "string"},
    "ref_b": {"type": "string"},
    # --- git facade additions ---
    "all_changes": {"type": "boolean"},
    "branch": {"type": "string"},
    "start_point": {"type": "string"},
    "switch": {"type": "boolean"},
    "force": {"type": "boolean"},
    "into": {"type": "string"},
    "source_branch": {"type": "string"},
    "merge_mode": {"type": "string", "enum": ["default", "ff-only", "no-ff"]},
    "expected_branch": {"type": "string"},
    "to_ref": {"type": "string"},
    "choice": {"type": "string", "enum": ["keep", "delete"]},
    "stash_index": {"type": "integer", "minimum": 0},
    "include_untracked": {"type": "boolean"},
    "commits": {"type": "string"},
    "user_name": {"type": "string"},
    "user_email": {"type": "string"},
    "source_ref": {"type": "string"},
    "ref": {"type": "string"},
    "max_chars": {"type": "integer", "minimum": 1, "maximum": 200000},
    "commit": {"type": "string"},
    "ancestor": {"type": "string"},
    "descendant": {"type": "string"},
    "new_worktree_branch": {"type": "string"},
}


def build_schema(server_url: str) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    for path, (operation_id, summary, operations) in _ACTIONS.items():
        fields = dict(_FIELDS)
        fields["operation"] = {"type": "string", "enum": operations}
        paths[path] = {"post": {"operationId": operation_id, "summary": summary, "x-openai-isConsequential": operation_id in {"bridgeEdit", "bridgeAsset", "bridgeGit", "bridgeValidate"}, "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": fields, "required": ["operation"], "additionalProperties": False}}}}, "responses": {"200": {"description": "Response"}}}}
    return {"openapi": "3.1.0", "info": {"title": "CGPT Bridge", "version": __version__}, "servers": [{"url": server_url.rstrip("/")}], "paths": paths}
