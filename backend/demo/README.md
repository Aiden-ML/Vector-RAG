# Vector 后端多进程演示指南

[English](README.en.md) · 简体中文

本目录提供独立于前端界面的后端多进程端到端验收演示，直接连接本地 Docker PostgreSQL 16 与 Qdrant，串联验证数据中台、Vector RAG 混合检索、Vector Agent 运行时、评测与实时轨迹导出以及 HS256 JWT 多租户隔离。

## 目录结构

- `run_full_demo.py`：在独立子进程中拉起 `vector-api`、`vector-worker` 与本地测试模型/OTLP 网关，按序执行四大核心模块与跨租户隔离验收场景，并输出结构化报告 `last_demo_report.json`（受 Git 忽略）。
- `demo_model_gateway.py`：本地兼容 OpenAI 协议的 `/v1/embeddings`（1024 维确定性特征哈希与私钥泄露断言）、`/v1/rerank`、`/v1/chat/completions`（支持工具调用、SSE 流式、长期记忆提炼、Plan/Goal/Subagent 与批量评测裁判响应）以及 OTLP `/v1/traces` 轨迹接收器。
- `sample_data/`：测试语料，包含 Markdown 架构文档（v1/v2）、Python 源码模块 `billing_engine.py` 以及含模拟 PEM 私钥标记的安全策略文档。

## 运行方式

前置条件：已在 `backend/` 下执行 `docker compose up -d --wait` 启动依赖服务，并运行过 `uv run alembic upgrade head`。

### 1. 自动跑完验收场景并生成报告

```powershell
cd backend
uv run python demo/run_full_demo.py
```

### 2. 常驻服务模式（供 OpenAPI / curl / 前端联调）

```powershell
cd backend
uv run python demo/run_full_demo.py --serve
```

常驻模式会预置演示语料与外部业务库连接，并在终端输出可直接使用的 `Authorization: Bearer <HS256-JWT>`，访问 `http://127.0.0.1:8000/docs` 即可在线调试全部后端接口。
