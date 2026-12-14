# Vector Backend Multiprocess Demo

English · [简体中文](README.md)

This directory runs an end-to-end backend verification suite using separate OS processes against local Docker PostgreSQL 16 and Qdrant, covering data ingestion, Vector RAG retrieval, the Agent runtime, batch evaluation, OTLP tracing, and HS256 JWT tenant isolation.

## Files

- `run_full_demo.py` spawns `vector-api`, `vector-worker`, and the local model/OTLP fixture gateway, executes the full verification flow, and writes an untracked `last_demo_report.json` summary.
- `demo_model_gateway.py` serves OpenAI-compatible `/v1/embeddings` (1024-dimensional deterministic hashing with secret-leak assertions), `/v1/rerank`, `/v1/chat/completions` (tool calls, SSE streaming, memory extraction, Plan/Goal/Subagent turns, and judge scoring), and an OTLP `/v1/traces` collector.
- `sample_data/` provides synthetic Markdown specs (v1/v2), `billing_engine.py`, and an incident policy containing a simulated PEM private-key block.

## Usage

Prerequisites: start dependencies from `backend/` with `docker compose up -d --wait` and apply migrations with `uv run alembic upgrade head`.

### 1. Run automated end-to-end verification

```sh
cd backend
uv run python demo/run_full_demo.py
```

### 2. Run in interactive server mode

```sh
cd backend
uv run python demo/run_full_demo.py --serve
```

Interactive mode seeds the sample knowledge base and external database fixture, then prints a signed `Authorization: Bearer <HS256-JWT>` token for testing endpoints interactively at `http://127.0.0.1:8000/docs`.
