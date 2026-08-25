from __future__ import annotations

MAX_TEXT_BYTES = 1 * 1024 * 1024
_TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".xml", ".sql", ".proto", ".graphql", ".gql", ".gd", ".gdshader",
    ".gdshaderinc", ".tscn", ".tres", ".godot", ".uid", ".cs", ".csproj", ".sln", ".props", ".targets",
    ".py", ".pyi", ".pytxt", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".html", ".htm", ".css", ".scss",
    ".sass", ".less", ".java", ".kt", ".kts", ".go", ".rs", ".c", ".cc", ".cpp", ".h", ".hpp", ".php",
    ".rb", ".sh", ".bash", ".zsh", ".bat", ".cmd", ".ps1", ".vue", ".svelte",
    ".service", ".timer", ".socket",
}
_IGNORED_PARTS = {
    ".git", ".hg", ".svn", ".cgpt-bridge", "node_modules", "__pycache__", ".venv", "venv", "env",
    "dist", "build", "out", "target", "coverage", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".godot", ".pnpm-store", "bin", "obj", ".next", ".nuxt", ".output", ".turbo", ".cache",
}
