# Vector backend demo

English · [简体中文](README.md)

This demo starts distinct backend processes against local Docker PostgreSQL 16 and Qdrant. It covers the data platform, Vector RAG, Agent, evaluation, tracing, and user isolation with HS256 JWTs.

- `run_full_demo.py` starts `vector-api`, `vector-worker`, and the local model and OTLP gateway. It runs the end-to-end checks and writes `last_demo_report.json`.
- `demo_model_gateway.py` provides OpenAI-compatible embeddings, reranking, and Chat Completions. It supports the fixture's 1024-dimensional embeddings, tooling, SSE, the Agent runtime memory and execution modes, the batch evaluation engine judge responses, and Phoenix-compatible OTLP ingestion.
- `sample_data/` contains synthetic architecture documentation, a billing source file, and an incident policy with a simulated PEM marker.

From `backend/`, start the dependencies with `docker compose up -d --wait` and apply migrations with `uv run alembic upgrade head`.

## Run automated checks

```sh
cd backend
uv run python demo/run_full_demo.py
```

## Explore the API interactively

```sh
cd backend
uv run python demo/run_full_demo.py --serve
```

Interactive mode loads the demo data and external database fixture. Use the test JWT printed in the terminal as the bearer credential when calling the loopback API at `http://127.0.0.1:8000/docs`.
