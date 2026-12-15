# Integration tests

[简体中文](README.md) · **English**

From `backend/`, start the local service dependencies and run the tests:

```sh
docker compose up -d --wait postgres qdrant
uv sync --locked
export VRAG_TEST_DATABASE_URL=postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag
export VRAG_TEST_QDRANT_URL=http://127.0.0.1:56333
uv run pytest -q tests/test_database.py tests/test_ingestion.py tests/test_rag.py tests/test_agent.py tests/test_agent_pro.py tests/test_agent_permissions_and_guardrails.py tests/test_agent_invocations_and_branching.py tests/test_evaluation_platform.py
```

Use `$env:NAME = 'value'` in PowerShell. For database dialect tests, also set `VRAG_TEST_POSTGRES_DSN` or `VRAG_TEST_MYSQL_DSN` to a disposable external database. See the [case catalog](../../backend/test_cases/README.en.md) for the scenarios.
