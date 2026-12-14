# Vector backend case catalog

English · [简体中文](README.md)

This catalog maps backend scenarios to the automated suites in `backend/tests/` and the [multiprocess demo](../demo/README.en.md). The IDs identify test cases and acceptance targets.

| Area | Cases | IDs | Main checks |
| --- | --- | --- | --- |
| Data platform | [Ingestion and data cases](01_data_platform_cases.en.md) | `TC-DATA-001`–`TC-DATA-020` | Parsing, redaction, versioning, leases, external database synchronization, SQL and dashboards |
| RAG | [Retrieval cases](02_rag_engine_cases.en.md) | `TC-RAG-001`–`TC-RAG-012` | Hybrid retrieval, visibility, reranking, citations, refusal, streaming |
| Agent | [Agent cases](03_agent_platform_cases.en.md) | `TC-AGENT-001`–`TC-AGENT-020` | Execution modes, storage, tools, workers, skills, MCP, and workspace |
| Evaluation | [Evaluation and telemetry cases](04_eval_telemetry_cases.en.md) | `TC-EVAL-001`–`TC-EVAL-012` | Spans, SSE, OTLP, ranking and ground truth metrics, experiment comparison, publication gates |
| Security | [Authentication and isolation cases](05_security_isolation_cases.en.md) | `TC-SEC-001`–`TC-SEC-010` | Production JWT rules, request limits, ownership, credential storage and workspace isolation |

## Datasets

- [Evaluation benchmark](datasets/eval_benchmark_dataset.json) covers retrieval and generation, expected refusals, and adversarial inputs.
- [SQL gateway cases](datasets/sql_gateway_cases.json) exercise the read-only rules with PostgreSQL and MySQL.

## Run the checks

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

Use disposable database services. See the [integration setup](../../tests/integration/README.en.md) for prerequisites.
