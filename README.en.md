<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/vector-rag-icon-dark.svg">
    <img src="docs/assets/vector-rag-icon.svg" width="84" height="84" alt="">
  </picture>
</p>

<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/vector-rag-wordmark-dark.svg">
    <img src="docs/assets/vector-rag-wordmark.svg" width="430" alt="Vector RAG">
  </picture>
</h1>

<p align="center"><a href="README.md">简体中文</a> · <strong>English</strong></p>

Vector RAG is a self-hosted Agentic RAG workspace for questions that span live business records and internal documents. To check whether an order can ship, for example, the Agent queries a read-only SQL gateway for the order status, retrieves the governing policy from a published knowledge base, and cites both sources in its response.

Online conversations and offline evaluations share the same execution pipeline. Inspect individual trace spans to review retrieved passages, tool calls, and stage latencies, or pin a dataset version to replay regressions after changing models, retrieval parameters, or Agent instructions.

## Run the local demo

Install Python 3.12 and Docker Compose v2.24 or later. From a clean checkout, run:

```sh
git clone https://github.com/Aiden-ML/Vector-RAG.git
cd Vector-RAG
python examples/configure.py
docker compose --profile demo --profile app up --build -d
```

`examples/configure.py` generates local `.env` files for the demo and exits without overwriting existing configuration. If environment files already exist, use a clean checkout or follow the [installation guide](docs/environment.en.md).

Open [`http://127.0.0.1:3080`](http://127.0.0.1:3080), register an account, and sign in. Add the demo model under **Settings → Models**, test the connection, and set it as the default:

| Model setting | Demo value |
| --- | --- |
| Provider type | OpenAI-compatible |
| Base URL | `http://demo-model:18990/v1` |
| API key | `vector-demo-model` |
| Model ID | `vector-demo-chat` |

The demo uses synthetic records and a deterministic model service so you can run every workflow without external API keys. Connect your own model provider to evaluate output quality on real inputs.

## Walk through one order

1. **Index a policy document.** Open **Data Assets**, create a knowledge base, and upload [`order-policy.md`](examples/fixtures/order-policy.md). Wait until the version status reaches `published`. Attach the knowledge base in chat, ask `What does the approval policy say about SO-1042?`, and open the inline citation to verify the source passage.
2. **Combine live SQL with policy retrieval.** Connect the sample database using the [database setup guide](examples/README.en.md#connect-the-example-database), then ask `Look up SO-1042 in the database and find the approval policy.` In the fixture database, order `SO-1042` totals USD 1,200 with status `awaiting_approval`; the policy requires finance approval above USD 1,000. Verify both the SQL receipt and the policy citation.
3. **Inspect traces and run a regression.** Open **Evaluation Hub** to inspect the turn's retrieval, tool, and generation spans. To run automated regressions, add the prompt and expected answer to a dataset and follow the [regression guide](examples/README.en.md#run-a-regression-through-vector).

The [guided demo](examples/README.en.md) also covers account recovery, the read-only SAP MCP fixture, and the evaluation assistant.

## Architecture and data flow

```mermaid
flowchart LR
    Browser["Browser"] --> Web["Web gateway"]
    Web --> API["Vector API"]
    API --> Agent["Vector Agent"]
    Agent --> Retrieval["Hybrid retrieval and citation check"]
    Agent --> Tools["Read-only SQL gateway and MCP"]
    Upload["Document upload and DB sync"] --> Jobs["PostgreSQL job queue"]
    Jobs --> Worker["Background worker"]
    Worker --> Index["Qdrant vector index"]
    Retrieval --> Index
    Retrieval --> Visibility["PostgreSQL version and access check"]
    Agent --> Traces["Run traces (OTLP / PG)"]
    API --> Jobs
    Worker --> Experiments["Dataset regression runs"]
```

- **Data platform and hybrid retrieval.** Background workers parse, redact, index, and publish document versions asynchronously. Qdrant executes dense and BM25 sparse retrieval, and PostgreSQL verifies that every candidate chunk belongs to an active published version owned by the caller. Live external queries pass through an AST-validated read-only SQL gateway.
- **Agent runtime.** A turn can combine knowledge retrieval, read-only SQL, an isolated user workspace, and on-demand MCP tools under `SKILL.md` procedures. Four permission tiers and human-in-the-loop (HITL) continuation control tool execution. Main chat and the evaluation assistant share the per-account model catalog.
- **Evaluation and observability.** Every RAG and Agent turn emits structured parent-child spans. Regression runs pin a dataset version, execute the Agent through the worker queue, score each example, and optionally relay anonymized operational metrics to an external collector.

## Retrieval, reranking, and faithfulness benchmarks

Vector RAG defaults to a lightweight **local `Qwen3-Reranker-0.6B`** for zero-pressure local deployment, and supports hot-swapping to external cloud rerankers (such as Alibaba Cloud DashScope `qwen3.7-text-rerank`, SiliconFlow, or custom `/rerank` endpoints) directly from **Settings → Models → Reranker**.

All metrics below are measured on public benchmarks (`BGE-M3` dense + `BM25` sparse RRF hybrid retrieval):

| Configuration & Benchmark | Retrieval (Top-50) | Reranking Metrics | End-to-End QA, Faithfulness & Refusal |
| --- | --- | --- | --- |
| **Local Default**<br>`BGE-M3 + BM25 + Local Qwen3-Reranker-0.6B`<br>*(Chinese High-Confusion RGB, 9,738 docs, 200 queries, `kimi-k3.1-pro`)* | Hit@50 **99.00%**<br>Recall@50 **91.41%** | Hit@5 **94.50%**<br>MRR@5 **0.7981**<br>nDCG@5 **0.6457**<br>Median latency ~1,100 ms | Answered accuracy **97.86%** (overall **91.50%**)<br>Valid citation rate **100.00%**<br>Faithfulness **95%+** (LLM judge **100%**) |
| **Cloud Reranker API**<br>`BGE-M3 + BM25 + Cloud qwen3.7-text-rerank`<br>*(Same 200 Chinese High-Confusion RGB queries)* | Hit@50 **99.00%**<br>Recall@50 **91.41%** | **Hit@10 98.50%** · Hit@5 **97.00%**<br>**MRR@10 0.8779** *(effective MRR ≈ 0.90 incl. unlabeled positives)*<br>**nDCG@10 0.8089** *(+15.3% over 0.6B)*<br>Median latency **655 ms** (0 local VRAM) | Preserves **100%** valid citations and **95%+** faithfulness with cleaner Top-5 evidence |
| **Two-Stage Refusal Defense**<br>`Threshold 0.45 + Local Multilingual mDeBERTa-v3`<br>*(Public FEVER 5k, 100 refusal + 200 answerable)* | Hit@50 **100.00%**<br>Recall@50 **100.00%** | Hit@10 **100.00%**<br>MRR@10 **1.0000**<br>nDCG@10 **1.0000** | Refusal catch rate **98.00%** (98/100)<br>False refusal rate **2.00%** (4/200)<br>3-way accuracy **94.00%** |

> Full runtime chain: **BGE-M3 dense + BM25 sparse hybrid retrieval → PostgreSQL visibility & parent hydration → Reranker (local 0.6B or external cloud API) → Stage-1 abstention threshold → Stage-2 local NLI verifier (`mDeBERTa-v3`) → Answer LLM with citation & grounding verification**. See [Installation and environment](docs/environment.en.md).

## Documentation and layout

| Task | Guide |
| --- | --- |
| Deploy a standalone instance or run from source | [Installation and environment](docs/environment.en.md) |
| Configure models, connect data sources, or inspect traces | [User guide](docs/user-guide.en.md) |
| Review storage schemas, pipelines, and HTTP API routes | [Backend architecture](backend/docs/ARCHITECTURE.en.md) |
| Run health checks, back up volumes, or cut a release | [Maintenance and release](docs/maintenance.en.md) |
| Run unit, integration, system, and Compose delivery suites | [Test catalog](tests/README.en.md) |
| Review pre-release scope and external integration boundaries | [Release notes](docs/release-notes.en.md) |

Repository layout: [`frontend/`](frontend/) hosts the web application and gateway; [`backend/`](backend/) contains the Vector API, worker, ingestion pipeline, hybrid retrieval, Agent runtime, and evaluation services; [`examples/`](examples/) provides demo configuration and fixtures; [`tests/`](tests/) documents test suites and Compose acceptance checks.

[Contributing](CONTRIBUTING.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Security](SECURITY.md) · [Support](SUPPORT.md) · [Changelog](CHANGELOG.md)

Vector RAG code is released under the [MIT License](LICENSE). See [third-party notices](docs/third-party.en.md) for bundled component and font licenses.
