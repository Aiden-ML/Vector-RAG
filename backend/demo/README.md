# Vector 后端完整可运行 Demo 指南

[English](README.en.md) · 简体中文

本目录提供一套**非空、真实多进程、全链路可演示**的 Vector 后端 Demo，直接对接本地 Docker PostgreSQL 16 与 Qdrant，完整覆盖 **数据中台 + Vector RAG + Vector Agent Pro + 评测与全链路实时监控 + HS256 JWT 安全隔离**。

## 目录内容

- `run_full_demo.py`：一键拉起真实 `vector-api`、`vector-worker` 与本地上下文感知模型/OTLP 网关，执行全套 4 大中台 + 安全隔离端到端演示，并生成结构化报告 `last_demo_report.json`。
- `demo_model_gateway.py`：本地兼容 OpenAI `/v1/embeddings`（1024 维语义特征哈希 + 私钥脱敏泄露检测）、`/v1/rerank`、`/v1/chat/completions`（支持工具调用、SSE 流式、Agno MemoryManager、Plan/Goal/Subagent、Ragas Judge）以及 Arize Phoenix 兼容 OTLP `/v1/traces` 接收器。
- `sample_data/`：企业演示语料（Markdown 架构规范 v1/v2、Python 源码模块 `billing_engine.py`、含模拟 PEM 私钥的安全策略文档）。

## 一键运行

前提：在 `backend/` 下已启动 `docker compose up -d --wait` 且执行过 `uv run alembic upgrade head`。

### 1. 全链路自动化演示（执行全部场景并输出验收报告）

```powershell
cd backend
uv run python demo/run_full_demo.py
```

### 2. 交互式常驻模式（预灌入全量数据与外部业务库，供 Swagger / curl / 前端直接体验）

```powershell
cd backend
uv run python demo/run_full_demo.py --serve
```

启动后终端会打印可直接复制使用的 `Authorization: Bearer <HS256-JWT>`，打开 `http://127.0.0.1:8000/docs` 即可实时调用全部接口。
