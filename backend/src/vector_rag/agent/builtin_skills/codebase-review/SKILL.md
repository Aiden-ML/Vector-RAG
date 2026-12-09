---
name: codebase-review
description: Grounded codebase and architecture inspection playbook using Vector hybrid/sparse search and read-only workspace file preview.
---

# Vector Codebase Review Skill

When the user asks about repository architecture, implementation details, or code paths:

1. Start with `vector_search_knowledge` using `mode="hybrid"` (or `mode="sparse"` for exact function/class/error identifiers).
2. If you need surrounding lines or directory structure, call `vector_list_workspace_files(scope="knowledge")` and `vector_read_workspace_file(scope="knowledge", path=..., start_line=..., end_line=...)`.
3. Never fabricate file paths, line ranges, or symbol names.
4. Cite retrieved knowledge chunks inline with exact `[ref:E#]` tags.
