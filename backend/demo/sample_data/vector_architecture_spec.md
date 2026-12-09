# Vector Enterprise AI Platform Architecture Specification

## 1. Core Storage Architecture

Vector runs on a strict two-database architecture with zero Redis, RabbitMQ, Celery, or SQLite dependencies:

- **PostgreSQL 16 (`vector_rag`)**: Stores data sources, encrypted external DB connections (Fernet AES-128-CBC + HMAC), document versions, cleaning reports, parent chunks, child metadata, staged database rows, watermarks, SQL audit logs, `FOR UPDATE SKIP LOCKED` leased job queues, Agno agent sessions & long-term memories (`vector_agent` schema), full-link execution traces (`vector_traces`), and Ragas/TrustRAG evaluation runs (`vector_eval_runs`).
- **Qdrant (`enterprise_chunks`)**: Stores 1024-dimensional Cosine dense vectors and BM25 sparse vectors with payload indexes on `user_id`, `doc_id`, `version`, `status`, and `is_active`.

## 2. Retrieval & Grounding SLA

| Component | Target Latency (P95) | Guarantee |
| --- | --- | --- |
| Hybrid Search (Dense + BM25 RRF) | <= 120 ms | Mandatory `user_id`, `status=published`, `is_active=true` pushdown |
| PostgreSQL Visibility Double-Check | <= 25 ms | Eliminates soft-deleted tombstones and mid-flight version flips |
| Citation Verification (`[ref:E#]`) | <= 5 ms | Any fabricated citation downgrades response status to `partial` |
| Read-Only SQL Gateway (SQLGlot) | <= 5000 ms | Whitelisted tables only, read-only transaction, max 200 rows / 4 MiB |

## 3. Agentic Execution Modes

Vector Agent supports five execution modes: `auto`, `rag_first`, `sql_first`, `plan`, and `goal`.
In `plan` mode, the agent explores read-only context and writes a structured execution plan to the user's isolated `artifacts/` workspace.
In `goal` mode, the agent iterates autonomously until citations and task objectives are verified with `[GOAL_COMPLETE]`.
