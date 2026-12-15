# Vector 后端测试用例目录

[English](README.en.md) · 简体中文

本目录整理了 Vector 后端的结构化测试用例矩阵与基准数据集，覆盖数据中台、RAG 检索、Agent 运行时、评测遥测及多租户安全边界，并与 `backend/tests/` 自动化测试集及 [`backend/demo/run_full_demo.py`](../demo/README.md) 多进程验收脚本对应。

## 模块覆盖矩阵

| 模块 | 用例文档 | 用例编号 | 核心覆盖范围 | 对应自动化测试文件 |
| --- | --- | --- | --- | --- |
| **1. 数据中台** | [01_data_platform_cases.md](./01_data_platform_cases.md) | `TC-DATA-001` ~ `TC-DATA-020` | 多格式解析（Markdown / AST 源码 / PDF）、敏感信息脱敏与质量门禁、版本去重与向量复用、PG `SKIP LOCKED` 租约与 fencing、软删除墓碑、外库水位增量同步与删除对账、AST 只读 SQL 网关与看板统计 | `tests/test_ingestion.py`<br>`tests/test_database.py`<br>`tests/test_release_gaps.py`<br>`tests/test_contracts.py` |
| **2. RAG 引擎** | [02_rag_engine_cases.md](./02_rag_engine_cases.md) | `TC-RAG-001` ~ `TC-RAG-012` | Hybrid (RRF) / Dense / Sparse 检索、PG 可见性二次核验、父块回填与定位、查询改写、Rerank 与故障回退、`[ref:E#]` 引用核验、无证据拒答、SSE 流式问答与配置校验 | `tests/test_rag.py`<br>`tests/test_qa_vr01_vr11.py` |
| **3. Agent 运行时** | [03_agent_platform_cases.md](./03_agent_platform_cases.md) | `TC-AGENT-001` ~ `TC-AGENT-020` | 五种执行模式（`auto`/`rag_first`/`sql_first`/`plan`/`goal`）、四档权限与 HITL 审批恢复、输入护栏、`@`/`/` 显式调用与会话分支、子智能体共享账本、工作区沙箱、网页抓取地址校验、异步记忆与后台任务队列、Skills 与双向 MCP | `tests/test_agent.py`<br>`tests/test_agent_pro.py`<br>`tests/test_agent_permissions_and_guardrails.py`<br>`tests/test_agent_invocations_and_branching.py`<br>`tests/test_qa_*.py` |
| **4. 评测与遥测** | [04_eval_telemetry_cases.md](./04_eval_telemetry_cases.md) | `TC-EVAL-001` ~ `TC-EVAL-012` | 全链路父子 Span 采集、实时 SSE 轨迹流、OTLP 导出、同步/异步批量评测与模型裁判、检索排序指标（`MRR`/`NDCG@K`/`Recall@K`）、生成指标（`EM`/`F1`/`ROUGE-L`）、负例拒答率与对抗防御率、实验 A/B 对比及版本发布门禁 | `tests/test_evaluation_platform.py`<br>`tests/test_end_to_end_demo_and_gaps.py`<br>`tests/test_qa_deep_fixes.py` |
| **5. 安全与多租户隔离** | [05_security_isolation_cases.md](./05_security_isolation_cases.md) | `TC-SEC-001` ~ `TC-SEC-010` | 生产 HS256 JWT 与调试头限制、评测助手委托令牌边界、全模块跨用户隔离、Fernet 凭据加密存储、历史私钥隔离修复、分块请求体限流与 Prometheus `/metrics` 鉴权 | `tests/test_contracts.py`<br>`tests/test_http_smoke_no_db.py`<br>`tests/test_frontend_alignment_apis.py`<br>`tests/test_release_gaps.py`<br>`tests/test_end_to_end_demo_and_gaps.py` |

## 基准测试数据集（`datasets/`）

- [`datasets/eval_benchmark_dataset.json`](./datasets/eval_benchmark_dataset.json)：检索生成与安全可信度综合评测集（涵盖正向检索问答、无证据拒答样本及提示注入/越权对抗样本）。
- [`datasets/sql_gateway_cases.json`](./datasets/sql_gateway_cases.json)：AST 只读 SQL 网关正负向测试语句集（覆盖 PostgreSQL 与 MySQL 方言）。

## 执行命令

```powershell
cd backend

# 1. 代码静态检查与格式校验
uv run ruff check src tests demo
uv run ruff format --check src tests demo

# 2. 运行全量 PostgreSQL 16 + Qdrant 自动化测试
$env:VRAG_TEST_DATABASE_URL="postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag"
$env:VRAG_TEST_QDRANT_URL="http://127.0.0.1:56333"
$env:VRAG_TEST_POSTGRES_DSN="postgresql+psycopg://vector:vector-local@127.0.0.1:55432/vector_rag"
uv run pytest -v

# 3. 运行多进程端到端后端演示（API + Worker + Gateway + PG16 + Qdrant）
uv run python demo/run_full_demo.py
```
