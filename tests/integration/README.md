# 集成测试

**简体中文** · [English](README.en.md)

从 `backend/` 启动本地依赖并运行测试：

```sh
docker compose up -d --wait postgres qdrant
uv sync --locked
export VRAG_TEST_DATABASE_URL=postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag
export VRAG_TEST_QDRANT_URL=http://127.0.0.1:56333
uv run pytest -q tests/test_database.py tests/test_ingestion.py tests/test_rag.py tests/test_agent.py tests/test_agent_pro.py tests/test_agent_permissions_and_guardrails.py tests/test_agent_invocations_and_branching.py tests/test_evaluation_platform.py
```

PowerShell 中用 `$env:NAME = 'value'`。测试数据库方言时，将 `VRAG_TEST_POSTGRES_DSN` 或 `VRAG_TEST_MYSQL_DSN` 指向可丢弃的外部测试库。场景见[测试用例目录](../../backend/test_cases/README.md)。
