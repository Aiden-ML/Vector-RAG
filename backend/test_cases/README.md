# Vector 全链路测试用例集（Test Case Suite）

[English](README.en.md) · 简体中文

本文件夹为 **Vector AgenticRAG 后端平台** 的完整结构化测试用例规范与自动化测试数据集，覆盖全部四大核心中台及生产安全隔离，并与 `backend/tests/` 自动化测试套件、`backend/demo/run_full_demo.py` 全链路真实多进程演示一一映射。

## 测试覆盖总览矩阵

| 模块 | 用例清单文档 | 用例编号范围 | 重点覆盖范围 | 对应自动化测试文件 |
| --- | --- | --- | --- | --- |
| **1. 数据中台** | [01_data_platform_cases.md](./01_data_platform_cases.md) | `TC-DATA-001` ~ `TC-DATA-020` | 多格式解析（MD/AST源码/PDF）、脱敏与质量门禁、版本/去重/增量复用、PG `SKIP LOCKED` 租约与 fencing、软删除墓碑、外部库探查/水位增量同步/删除对账、SQLGlot 只读网关与审计、看板统计 | `tests/test_ingestion.py`<br>`tests/test_database.py`<br>`tests/test_release_gaps.py`<br>`tests/test_contracts.py` |
| **2. RAG 引擎** | [02_rag_engine_cases.md](./02_rag_engine_cases.md) | `TC-RAG-001` ~ `TC-RAG-012` | Hybrid(RRF)/Dense/Sparse 检索、PG 可见性二次核验、父块回填与定位、Query 改写、Rerank 与降级回退、严格 `[ref:E#]` 引用核验、无证据拒答、SSE 流式问答、配置 fail-closed | `tests/test_rag.py` |
| **3. Agent 平台** | [03_agent_platform_cases.md](./03_agent_platform_cases.md) | `TC-AGENT-001` ~ `TC-AGENT-020` | 5 种模式（`auto`/`rag_first`/`sql_first`/`plan`/`goal`）、9 个绑定工具、Subagent 委派共享账本、Workspace 树预览与沙箱越界防护、Web SSRF 防护、持久会话、PG 异步记忆队列（`MemoryManager`）、后台任务队列与取消、Skills、双端 MCP、AgentOS Team、SSE 流式 | `tests/test_agent.py`<br>`tests/test_agent_pro.py`<br>`tests/test_end_to_end_demo_and_gaps.py` |
| **4. 评测与实时监控** | [04_eval_telemetry_cases.md](./04_eval_telemetry_cases.md) | `TC-EVAL-001` ~ `TC-EVAL-012` | 全链路 Span 瀑布图、实时 SSE 监控推送、OpenInference OTLP/Phoenix 导出、Ragas + LLM-as-a-Judge、IR 指标（`MRR`/`NDCG@K`/`Recall@K`）、生成指标（`EM`/`F1`/`ROUGE-L`）、TrustRAG 拒答率与对抗 ASR、A/B 实验对比、版本发布门禁闭环 | `tests/test_evaluation_platform.py`<br>`tests/test_end_to_end_demo_and_gaps.py` |
| **5. 安全与多租户隔离** | [05_security_isolation_cases.md](./05_security_isolation_cases.md) | `TC-SEC-001` ~ `TC-SEC-010` | 生产 HS256 JWT 校验、禁用调试头、全 4 大中台跨用户隔离、Fernet 密文连接串、历史私钥索引清理、分块请求体限流、Prometheus `/metrics` 鉴权 | `tests/test_contracts.py`<br>`tests/test_release_gaps.py`<br>`tests/test_end_to_end_demo_and_gaps.py` |

## 自动化测试数据集（`datasets/`）

- [datasets/eval_benchmark_dataset.json](./datasets/eval_benchmark_dataset.json)：Ragas + TrustRAG 综合评测基准集（正向 IR/生成用例 + 负例拒答用例 + 提示注入/越权对抗用例），由自动化测试直接加载执行。
- [datasets/sql_gateway_cases.json](./datasets/sql_gateway_cases.json)：SQLGlot 只读 SQL 网关安全/危险语句测试集（PostgreSQL 与 MySQL 双引擎）。

## 一键执行命令

```powershell
cd backend

# 1. 代码规范与静态检查
uv run ruff check src tests demo
uv run ruff format --check src tests demo

# 2. 全量真实 PostgreSQL 16 + Qdrant 自动化测试
$env:VRAG_TEST_DATABASE_URL="postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag"
$env:VRAG_TEST_QDRANT_URL="http://127.0.0.1:56333"
$env:VRAG_TEST_POSTGRES_DSN="postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag"
uv run pytest -v

# 3. 真实多进程全链路后端 Demo（API + Worker + Gateway + PG16 + Qdrant）
uv run python demo/run_full_demo.py
```
