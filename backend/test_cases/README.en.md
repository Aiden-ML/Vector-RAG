# Vector Backend Test Case Catalog

English · [简体中文](README.md)

This catalog maps backend verification scenarios to the automated pytest suites under `backend/tests/` and the [multiprocess demo](../demo/README.en.md).

## Coverage matrix

| Area | Case specification | Case IDs | Scope | Automated test suites |
| --- | --- | --- | --- | --- |
| **1. Data platform** | [Ingestion and data cases](01_data_platform_cases.en.md) | `TC-DATA-001`–`TC-DATA-020` | Markdown, AST code, and PDF parsing; redaction and quality gates; deduplication and vector reuse; `SKIP LOCKED` leases and fencing; incremental database sync and reconciliation; AST read-only SQL gateway and dashboards | `tests/test_ingestion.py`<br>`tests/test_database.py`<br>`tests/test_release_gaps.py`<br>`tests/test_contracts.py` |
| **2. RAG engine** | [Retrieval cases](02_rag_engine_cases.en.md) | `TC-RAG-001`–`TC-RAG-012` | Hybrid (RRF), dense, and sparse modes; PostgreSQL visibility hydration; query rewriting; reranking with fallback; inline `[ref:E#]` citation verification; evidence-free refusal; SSE streaming | `tests/test_rag.py`<br>`tests/test_qa_vr01_vr11.py` |
| **3. Agent runtime** | [Agent cases](03_agent_platform_cases.en.md) | `TC-AGENT-001`–`TC-AGENT-020` | Execution modes (`auto`, `rag_first`, `sql_first`, `plan`, `goal`); 4-tier permissions, HITL continuation, and guardrails; explicit `@` / `/` invocations and session branching; subagent shared ledgers; workspace sandbox; webpage SSRF checks; async memory and task queues; skills and MCP | `tests/test_agent.py`<br>`tests/test_agent_pro.py`<br>`tests/test_agent_permissions_and_guardrails.py`<br>`tests/test_agent_invocations_and_branching.py`<br>`tests/test_qa_*.py` |
| **4. Evaluation and telemetry** | [Evaluation and telemetry cases](04_eval_telemetry_cases.en.md) | `TC-EVAL-001`–`TC-EVAL-012` | End-to-end span trees, live SSE trace streaming, OTLP export, sync/async batch evaluation with LLM judges, IR ranking (`MRR`, `NDCG@K`, `Recall@K`), generation overlap (`EM`, `F1`, `ROUGE-L`), refusal and adversarial defense rates, A/B run comparison, and version release gates | `tests/test_evaluation_platform.py`<br>`tests/test_end_to_end_demo_and_gaps.py`<br>`tests/test_qa_deep_fixes.py` |
| **5. Security and isolation** | [Authentication and isolation cases](05_security_isolation_cases.en.md) | `TC-SEC-001`–`TC-SEC-010` | Production HS256 JWT enforcement, delegated assistant-token boundaries, four-pillar cross-account isolation, Fernet credential encryption, historical key remediation, chunked body limits, and `/metrics` Bearer auth | `tests/test_contracts.py`<br>`tests/test_http_smoke_no_db.py`<br>`tests/test_frontend_alignment_apis.py`<br>`tests/test_release_gaps.py`<br>`tests/test_end_to_end_demo_and_gaps.py` |

## Benchmark datasets (`datasets/`)

- [`datasets/eval_benchmark_dataset.json`](datasets/eval_benchmark_dataset.json) — evaluation fixture covering grounded Q&A, expected refusals, and prompt-injection/unauthorized-SQL adversarial prompts.
- [`datasets/sql_gateway_cases.json`](datasets/sql_gateway_cases.json) — allowed and blocked SQL statements tested against both PostgreSQL and MySQL AST rules.

## Run commands

```powershell
cd backend
uv run ruff check src tests demo
uv run ruff format --check src tests demo
$env:VRAG_TEST_DATABASE_URL="postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag"
$env:VRAG_TEST_QDRANT_URL="http://127.0.0.1:56333"
$env:VRAG_TEST_POSTGRES_DSN="postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag"
uv run pytest -v
uv run python demo/run_full_demo.py
```

Point test DSNs only at disposable databases. See [Integration tests](../../tests/integration/README.en.md) for local setup prerequisites.
