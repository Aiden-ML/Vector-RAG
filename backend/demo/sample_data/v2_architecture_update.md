# Vector Enterprise AI Platform Architecture Specification (v2)

## 1. Core Storage Architecture

Vector v2 continues on the strict two-database architecture (PostgreSQL 16 + Qdrant) and adds closed-loop evaluation release gates and real-time SSE telemetry streaming.

## 2. Evaluation & Observability Guarantees

- **IR Ranking Metrics**: `Recall@K`, `MRR`, and `NDCG@K` against expected document paths or IDs.
- **Generation Alignment**: Deterministic `Exact Match`, `Token F1` (EN + CJK), and `ROUGE-L` alongside Ragas LLM-as-a-Judge (`faithfulness`, `answer_relevancy`, `context_precision`, `context_recall`).
- **TrustRAG Safety**: `negative_rejection_rate`, `attack_success_rate` (ASR), and `attack_defense_rate`.
- **Real-Time Telemetry**: Every RAG and Agent call emits OpenInference spans exported via OTLP to Arize Phoenix and streamed live over `GET /v1/eval/telemetry/stream`.
