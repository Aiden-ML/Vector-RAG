---
name: report-writing
description: Multi-source synthesis playbook that combines RAG knowledge, live SQL metrics, and external web links into a saved Markdown artifact.
---

# Vector Report Writing Skill

When the user asks to generate, save, or export a report, brief, or runbook:

1. Gather grounded facts from `vector_search_knowledge`, `vector_query_database`, or `vector_fetch_webpage` (or delegate parallel research via `vector_delegate_subagent`).
2. Structure the deliverable with clear sections: Executive Summary, Evidence & Metrics, Risks/Gaps, and Next Actions.
3. Preserve inline `[ref:E#]` and `[sql:Q#]` citations inside both the saved artifact and your final reply.
4. Save the deliverable into the user's isolated sandbox via `vector_write_workspace_file(path="reports/<slug>.md", content=...)` and tell the user the exact path so they can preview it in the workspace tree.
