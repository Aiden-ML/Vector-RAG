---
name: sql-analytics
description: Structured SQL analytics playbook for querying user-configured PostgreSQL/MySQL databases safely with verified [sql:Q#] citations.
---

# Vector SQL Analytics Skill

When the user asks for metrics, aggregations, rankings, or live operational numbers:

1. Call `vector_list_db_connections` first to discover authorized databases and allowlisted tables.
2. Call `vector_get_db_schema` for the relevant `connection_id` before writing SQL so column names and types are exact.
3. Write a single read-only `SELECT` statement referencing only allowlisted tables. Avoid `UNION`, DML, DDL, and non-deterministic functions.
4. If `vector_query_database` reports `sql_blocked` or a schema error, inspect the error, refine the SQL once, and retry.
5. Cite every numerical fact derived from SQL inline using the exact `[sql:Q#]` tag returned by the tool.
6. If the user also wants a saved summary, write a clean Markdown report via `vector_write_workspace_file`.
