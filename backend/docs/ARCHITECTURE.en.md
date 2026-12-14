# Vector RAG Architecture

English · [简体中文](ARCHITECTURE.md)

Every document uploaded to Vector RAG moves through five stages before appearing in an answer: parsing and redaction, vector indexing, atomic publication, hybrid retrieval, and inline citation verification. The data platform tracks immutable originals, document versions, and lineage. The retrieval pipeline runs hybrid search and verifies visibility against PostgreSQL. Vector Agent combines retrieved passages with read-only SQL and external MCP tools in a single stateful turn, while the evaluation platform records full traces and replays versioned datasets against the same Agent pipeline.

To trace how a single answer is produced, start with [Retrieval and answers](#retrieval-and-answers) and [Agent](#agent). To measure the effect of a model, retrieval, or prompt change, jump to [Internal regression and external metrics](#internal-regression-and-external-metrics).

## Code entry points

| Area | Entry point | Responsibility |
| --- | --- | --- |
| Ingestion and publication | [`worker.py`](../src/vector_rag/worker.py) · [`indexing.py`](../src/vector_rag/indexing.py) | Claim queued jobs, renew leases, switch active versions, and clean up failed builds |
| External databases | [`db_sync.py`](../src/vector_rag/db_sync.py) · [`sql_gateway.py`](../src/vector_rag/sql_gateway.py) | Run composite-watermark incremental sync with row lineage and enforce AST-validated read-only queries |
| Hybrid retrieval | [`rag/`](../src/vector_rag/rag/) | Rewrite queries, fuse dense and BM25 candidates, verify PostgreSQL visibility, rerank, and check citations |
| Agent runtime | [`agent/`](../src/vector_rag/agent/) | Manage sessions and long-term memory, orchestrate tools and subagents, and enforce permission tiers and workspace isolation |
| Evaluation and telemetry | [`eval_center/`](../src/vector_rag/eval_center/) | Capture parent-child spans, export OTLP traces, score batch runs, and enforce version publication gates |
| Evaluation API and worker | [`api_eval.py`](../src/vector_rag/api_eval.py) · [`worker.py`](../src/vector_rag/worker.py) | Serve the dashboard, freeze dataset samples, and process queued evaluation runs |

## Startup

1. From `backend/`, start PostgreSQL and Qdrant with `docker compose up -d --wait`. The stores use loopback ports `55432` and `56333` and persist state in Compose volumes.
2. Copy `.env.example` to `.env`, run `uv sync --locked`, and configure an OpenAI-compatible 1024-dimensional embedding provider in `VRAG_EMBEDDING_*`.
3. Generate a Fernet key for `VRAG_FERNET_KEY` and apply database migrations:

   ```sh
   uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   uv run alembic upgrade head
   ```

4. Start `uv run vector-api` and `uv run vector-worker` in separate terminals. Both processes share PostgreSQL, Qdrant, and the originals directory. The API listens on `http://127.0.0.1:8000` by default and serves OpenAPI docs at `/docs`. For containerized deployment, run `docker compose --profile app up -d --build`; migrations finish before the non-root API and worker containers start.

### Service coordination and runtime settings

- **Evaluation deployment.** The web application calls Vector API for the dashboard. Run `alembic upgrade head` before starting the new API and worker. Back up PostgreSQL to preserve datasets and results.
- **Assistant model routing.** The evaluation assistant keeps its conversations in the evaluation service while delegating model execution back to the Vector API using the account's shared model catalog. Provider API keys remain encrypted in Vector and are never exposed to the evaluation service.
- **Connection lifecycle.** External database probes, read-only queries, and sync jobs open connections on demand and close them immediately afterward. Agent turns open only the selected or explicitly invoked MCP sessions for the duration of the turn. Long-lived MCP servers run as independent HTTP services; set `startup: false` in `librechat.yaml` to skip gateway startup probing.
- **Health and metrics.** `/health/live` checks the API process. `/health/ready` and `/health` verify PostgreSQL and Qdrant connectivity and return HTTP 503 on failure. When `VRAG_METRICS_TOKEN` is set, Prometheus can scrape tenant-free job and version counters from `/metrics` with a Bearer token. Containerized services read `VRAG_CONTAINER_DATABASE_URL` and `VRAG_CONTAINER_QDRANT_URL`.
- **Production authentication.** Production disables debug headers and requires `VRAG_JWT_SECRET`, `VRAG_JWT_ISSUER`, and `VRAG_JWT_AUDIENCE`. HS256 Bearer tokens must include `sub`, `exp`, `iss`, and `aud`, where `sub` contains up to 128 ASCII letters, digits, underscores, or hyphens. Development and test setups can explicitly enable `VRAG_ALLOW_DEBUG_HEADER=true` to accept `X-User-ID`; whenever a `Bearer` token is present, the API validates it unconditionally.

## Storage and publishing

| Store | Contents |
| --- | --- |
| PostgreSQL 16 (`vector_rag`) | Sources, Fernet-encrypted database credentials, cached schemas, document versions, cleaning reports, parent and child chunk metadata, `staged_rows`, watermarks, job queue state, and SQL audit logs |
| Qdrant (`vector_chunks`) | 1024-dimensional cosine dense vectors and BM25 sparse vectors, with metadata indexes for account, document, version and publication state |
| Object store (`./data/originals`) | Immutable original files addressed by `{user_id}/{sha256}`; reversible directory encoding preserves case-sensitive user IDs on Windows |

### Versioning and consistency protocol

- **Serialized version allocation.** A PostgreSQL advisory lock serializes version allocation per `(user_id, source_id, logical_path)` and records the original file, version row, and indexing job in a single transaction. With `deduplicate=true`, uploading content identical to the latest version reuses that version; calling `/rebuild` always allocates a new version.
- **Leased workers and two-phase publication.** Workers claim jobs with `FOR UPDATE SKIP LOCKED`, increment a monotonic `fencing_token`, and renew leases on a dedicated heartbeat connection. A session-level document lock orders Qdrant writes, version activation, and deletion:
  1. **Indexing.** Workers write inactive child vectors to Qdrant in batches (committing PostgreSQL transactions before network calls), record cleaning reports and lineage, and enqueue a `project` job. Terminal indexing failures automatically schedule a per-version cleanup job to erase partial vectors.
  2. **Publication.** The `project` job activates the new version's Qdrant points, commits `active_version` in PostgreSQL, and then deactivates older points. If old-point deactivation fails transiently, the new version stays searchable while cleanup retries; PostgreSQL visibility checks filter out overlapping candidates during transitions.
  3. **Soft deletion.** Deletion commits a PostgreSQL tombstone and cancels pending jobs in one transaction before scheduling asynchronous Qdrant vector removal.
- **Parsing, redaction, and vector reuse.** Markdown splits preserve heading hierarchy and fenced code blocks; source code parents preserve complete Tree-sitter AST symbols; PDFs extract text-layer content with 1-based physical page numbers. Empty, corrupt, oversized, or low-signal files are rejected by the quality gate while retaining originals and rejection reports. Parent and child chunks store redacted text. Unchanged redacted chunks reuse vectors from the previous active version when the embedding configuration matches.
- **Historical secret remediation.** `uv run vector-redact-index` audits indexed versions for PEM private-key markers. Passing `--apply` quarantines affected versions, hides their parent chunks, and queues Qdrant vector deletion; rebuild quarantined active documents from their saved originals to restore search.

## Retrieval and answers

The retrieval pipeline in `src/vector_rag/rag/` runs four asynchronous stages followed by deterministic citation verification:

1. **`VectorQueryRewriter`** optionally rewrites the user query through `VRAG_LLM_*`; if unconfigured or unreachable, it falls back to the original query and records a warning.
2. **`VectorQdrantHybridRetriever`** serves dense, BM25, hybrid and hybrid-with-graph retrieval from one index. Qdrant applies account, publication and source filters. Graph retrieval follows visible relationships to existing chunks and merges them with document candidates using RRF.
3. **`VectorVisibilityHydrator`** verifies every candidate against [`visible_chunk_ids`](../src/vector_rag/core/visibility.py) in PostgreSQL to drop deleted or superseded versions, then hydrates full `ParentChunk` text and locators in bulk.
4. **`VectorReranker`** calls the local default `Qwen/Qwen3-Reranker-0.6B` endpoint unless the caller has saved an external reranker under `/v1/models/rerank`, in which case a request-scoped `use_rerank_override` routes that turn to the external service without affecting other accounts. Both OpenAI/Jina `/rerank` and Alibaba Cloud DashScope `/text-rerank` payloads are detected automatically. Graph candidates include the verified path and excerpts during scoring while preserving original chunks and citations. When `VRAG_RERANK_ABSTENTION_THRESHOLD` is set and the Top-1 rerank score falls below it, the search returns empty evidence with `below_rerank_threshold` so irrelevant passages never reach the generator.

The default hybrid search fetches 50 candidates per route, fuses them with RRF, verifies visibility, and reranks up to 50 passages to return ten. Graph retrieval and query rewriting stay off by default. Generation and optional query rewriting prefer the account's default model and fall back to `VRAG_LLM_*`; for reasoning endpoints that require a fixed sampling temperature (such as `kimi-k3*`), the client normalizes `temperature` to `1.0`.

With [local verification enabled](../../docs/environment.en.md#enable-local-fact-verification-after-reranking), regular and streaming answers share the [fact verification pipeline](../src/vector_rag/rag/facts.py). `FactModel` inspects `config.json` in the local directory and supports both standard 3-class NLI models (such as multilingual `mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`, running passage-level classification with a `0.50` confidence floor followed by sentence-level evidence selection) and legacy Longformer checkpoints. Weights load lazily on first inference and never hit remote hubs at runtime.

- **Claim verification:** Pass a statement with `answer_mode=verify_claim`. The verifier classifies up to ten visible passages and extracts decisive sentences. Only when a clear verdict has supporting quotes does the answer model receive the claim, source ID, title, preliminary verdict, and quotes; conflicts, missing quotes, or disagreement return `INSUFFICIENT`.
- **Open questions:** The answer model proposes up to three claims from visible passages, the verifier filters supporting quotes, and the server returns the selected text with verified citations. The Agent knowledge tool applies the same filtering before the final response is checked.

The following flow applies when local verification is disabled.

When no visible evidence survives filtering, the answer pipeline returns `status=insufficient_evidence` without calling the LLM. Otherwise, `VectorPromptBuilder` requires inline citations such as `[ref:E1]`, and `VectorCitationVerifier` checks every cited ID against the turn's retrieved set—downgrading fabricated or missing citations to `status=partial` with `invalid_citations` and `warnings`.

| Route | Purpose |
| --- | --- |
| `GET /v1/rag/capabilities` | Report Vector retrieval modes, pipeline stages and model availability |
| `POST /v1/rag/search` | Run hybrid, dense, or sparse search and return ranked evidence with `ref_id`, parent text, `locator`, and stage timings |
| `POST /v1/rag/answer` | Execute retrieval and grounded generation synchronously with citation verification |
| `POST /v1/rag/answer/stream` | Stream SSE `evidences`, `delta` chunks, and a `final` event carrying verified citations |
| `GET/PUT/DELETE /v1/models/rerank` | Read, save, or reset the caller's external reranker configuration (API keys stored with Fernet encryption) |
| `POST /v1/models/rerank/discover`, `POST .../probe` | Discover available rerank models from an external endpoint or run a live connectivity and latency probe |

## Agent

Vector Agent (`src/vector_rag/agent/`) shares the main PostgreSQL instance and `SKIP LOCKED` job queue:

- **Stateful sessions and async long-term memory.** Sessions (`vector_agent_sessions`), user memories (`vector_agent_memories`), and approvals (`vector_agent_approvals`) live in the `vector_agent` schema. Online turns inject existing memories immediately and enqueue `kind='memory_extract'` jobs on completion so `vector-worker` extracts and persists new memories off the hot path.
- **Background tasks and turn budgets.** `POST /v1/agent/tasks` queues long-running turns (`kind='agent_task'`) with lease renewal, fencing, polling, and cancellation. Every turn enforces both tool-step limits and a shared model-call and wall-clock budget (`_TurnBudget`).
- **Owner-bound tools and specialist subagents.** Server closures bind `user_id` across knowledge search, database discovery, schema inspection, read-only SQL, isolated workspace operations (`knowledge` read-only view and `artifacts` sandbox), public webpage reading (`vector_fetch_webpage`), and delegation to `knowledge_researcher`, `data_analyst`, and `report_writer` subagents. Subagents run with isolated message contexts while sharing the parent turn's `VectorTurnLedger` and call budget.
- **Explicit invocations and session branching.** Prompts support `@kb:<id>` and `@db:<id>` scope filters, `@subagent` specialist targeting, `/skill:<name>` full `SKILL.md` procedure injection, and `/mcp:<server>` on-demand MCP activation. Any non-empty session can fork new branches from a chosen historical run.
- **Execution modes.** `auto` runs standard tool loops; `rag_first` pre-injects retrieved passages; `sql_first` pre-injects available database schemas; `plan` explores with read-only tools and writes structured steps to `artifacts/plans/` before optional execution; `goal` runs iterative self-checks requiring `[GOAL_COMPLETE]` and valid citations.
- **Permission tiers, HITL continuation, and guardrails.** Four modes map tool risk levels to runtime confirmation requirements: `ask_every`, `default`, `auto` (UI default: auto-approves reads, prompts on writes, subagent delegation, and external MCP tools), and `full_auto` (API field default). Input hooks enforce prompt-injection and PII guardrails (returning HTTP 422 `guardrail_blocked` when triggered), while `VRAG_AGENT_COMPRESS_TOOL_RESULTS` enables optional tool-output compression. Read-only SQL enforcement, tenant ownership, workspace path sandboxing, and webpage IP filtering remain active in every mode.
- **MCP client/server and AgentOS.** Vector connects to configured external MCP servers on demand, exposes its own RAG, SQL, and workspace tools via `uv run vector-mcp`, and provides an optional single-user `uv run vector-agent-os` server on port `7777` registering `vector-assistant` and `vector-team`.

| Route | Purpose |
| --- | --- |
| `GET /v1/agent/capabilities`, `/skills`, `/invocations` | List tools, modes, subagents, local skills, and account-scoped `@` / `/` invocation targets |
| `GET /v1/agent/permissions` | Inspect the four permission modes, tool risk tiers, guardrails, and invariant security boundaries |
| `POST /v1/agent/chat`, `/chat/stream` | Execute synchronous or SSE-streamed stateful turns (emitting `approval_required` when paused) |
| `POST /v1/agent/runs/{run_id}/continue` | Submit approval or rejection decisions to resume a paused run |
| `POST/GET /v1/agent/tasks`, `GET/DELETE /v1/agent/tasks/{id}` | Enqueue, list, poll, or cancel background Agent tasks |
| `GET /v1/agent/workspace/tree`, `GET/PUT/DELETE /v1/agent/workspace/file` | Browse the `knowledge` and `artifacts` trees, preview knowledge files, or manage sandbox artifacts |
| `GET /v1/agent/sessions`, `GET/DELETE /v1/agent/sessions/{id}` | List, inspect, or delete owned conversation sessions |
| `POST /v1/agent/sessions/{id}/branch`, `GET .../branches` | Fork a new session from a historical run or paginate child branches |
| `GET/POST /v1/agent/memories`, `DELETE /v1/agent/memories/{id}` | List, create, or delete owned cross-session memories |

## Evaluation and observability

The evaluation layer in `src/vector_rag/eval_center/` persists traces (`vector_traces`) and batch runs (`vector_eval_runs`) in PostgreSQL, streams live updates over SSE, and exports spans over OpenTelemetry:

- **End-to-end spans and live SSE.** Every `/v1/rag/*` and `/v1/agent/*` turn records child spans from query rewrite, embedding, Qdrant retrieval, PostgreSQL visibility hydration, and reranking through generation, tool calls, and citation checks. It computes `citation_accuracy`, `context_coverage`, `retrieval_hit`, and `overall_score`, and pushes newly committed traces over `GET /v1/eval/telemetry/stream`.
- **External metrics relay.** When enabled, the relay sends durations, statuses, and counts. Graph requests add a graph-retrieval child span with candidate count and latency.
- **Batch metrics and publication gates.** Batch runs compute retrieval ranking (`Recall@K`, `MRR`, `NDCG@K`), bilingual answer overlap (`EM`, `Token F1`, `ROUGE-L`), refusal and adversarial safety (`negative_rejection_rate`, `attack_success_rate`, `attack_defense_rate`), and optional LLM-judge scores (`faithfulness`, `answer_relevancy`, `context_precision`, `context_recall`). Runs execute synchronously or via the PostgreSQL worker queue, support A/B comparisons, and can gate `evaluating` document versions before publication.

| Route | Purpose |
| --- | --- |
| `GET /v1/eval/capabilities` | Report available metrics, OTLP export state, and live telemetry endpoints |
| `GET /v1/eval/telemetry/summary`, `/traces`, `/traces/{id}` | Query windowed KPIs (p50/p95 latency, success rate, tokens, citation accuracy), trace lists, and span trees |
| `GET /v1/eval/telemetry/stream` | Subscribe to an initial SSE `snapshot` followed by live account-scoped `trace` events |
| `POST/GET /v1/eval/runs`, `GET /v1/eval/runs/{eval_id}` | Start synchronous or queued batch evaluations and inspect per-example scores |
| `GET /v1/eval/compare?run_a=...&run_b=...` | Compare metrics and latencies across two runs, highlighting improvements and regressions |
| `POST /v1/eval/versions/{doc_id}/{version}/gate` | Run quality-gate checks on an `evaluating` version to trigger publication or cleanup |

### Internal regression and external metrics

Save a dataset snapshot with `POST /v1/eval/datasets`, then queue a run with `POST /v1/eval/datasets/{id}/runs`. The worker evaluates the saved cases through the RAG or Agent path. Each run retains the dataset ID for comparisons.

Register relationships backed by published chunks with `POST /v1/rag/relationships` using existing `doc_id`, `version`, and `chunk_id` values. Add names or abbreviations for the starting entity in `entity_aliases`. On repeated registration, an empty array clears the aliases, while omitting the field preserves them.

Select hybrid with graph in the knowledge-base recall view, or set `mode=hybrid_graph`. Retrieval tries business identifiers and unique aliases before grounding the query in existing semantically similar chunks. Ambiguous names fall back to document retrieval. PostgreSQL checks authorization and the active version at each of at most two hops. When the request sets `use_rerank` and a reranker is configured, the same reranker scores candidate relationships at each hop. The result includes `graph_path` and uses the existing Qdrant chunks and vectors.

Enabling the [external metrics relay](../../docs/environment.en.md#enable-external-metrics-export) exports operational timings, status codes, and counts without user prompts or answers; full traces remain inside the evaluation dashboard.

## Data-to-retrieval contract

- **Version lifecycle.** Versions normally progress `pending → processing → published`. When `VRAG_EVALUATION_ENABLED=true` and `VRAG_EVALUATION_TOKEN` are set, indexed candidates pause at `evaluating`. Submitting `evaluation_id` and `passed` to `POST /v1/data/documents/{id}/versions/{version}/evaluation` with owner credentials and `X-Evaluation-Token` either queues `project` publication or retains the current active version and cleans up candidate vectors.
- **Deterministic chunk IDs.** Parent and child IDs are deterministic; each child UUIDv5 is derived from `(user_id, doc_id, version, chunk_index)`.
- **Payload and locators.** Qdrant payloads store `user_id`, `source_id`, `source_type`, `doc_id`, `version`, `is_active`, `status`, `parent_id`, `chunk_id`, redacted `content`, `content_hash`, and `locator` (`file_path`, `heading`, `page_number`, and 1-based `line_start` / `line_end`).
- **Lineage.** Lineage responses link the source, original SHA-256, version, cleaning report, parent and child records, and Qdrant collection; database-backed assets add connection ID, connection `revision`, source table, and row-identity hash.

## Data API

All data-management endpoints use the `/v1/data` prefix. Error responses return `code`, `message`, and `request_id`. List routes accept `offset` and `limit` (default 50) and return `{"items": [...], "total": N}` when `include_total=true` is passed.

| Route | Purpose |
| --- | --- |
| `/sources`, `/sources/{id}` | Create, inspect, rename, or delete `file`, `code`, and `database` sources |
| `POST /sources/{id}/documents` | Upload a file via multipart form with optional relative `path` and `deduplicate` flag |
| `/documents`, `/documents/{id}/versions` | Paginate documents and versions, filtering by `source_id`, `source_type`, `status`, or `keyword` |
| `/documents/{id}/versions/{version}/cleaning-report`, `/lineage`, `/parents/{parent_id}` | Read cleaning reports, lineage provenance, chunk locators, and authorized parent text |
| `POST /documents/{id}/rebuild`, `DELETE /documents/{id}` | Rebuild a new version from the stored original or soft-delete the document |
| `/jobs/{id}`, `POST /jobs/{id}/retry` | Poll job status or retry transient failures |
| `/db-connections`, `/db-connections/{id}` | Manage external database connections (`dsn` is write-only and Fernet-encrypted at rest) |
| `/db-connections/{id}/schema`, `POST /db-connections/{id}/probe` | Read cached table schemas or probe the source database (`?refresh=true` forces a refresh) |
| `POST /db-connections/{id}/sync`, `POST /db-connections/{id}/query` | Enqueue incremental watermark sync or run a bounded read-only `SELECT` |
| `/dashboard/overview`, `/dashboard/jobs` | View asset counts, job failure rates, cleaning stats, reused-embedding savings, and 24-hour SQL audit metrics |

Use `uv run vector-import` to import a local directory in bulk (supplying a production JWT via `VRAG_IMPORT_TOKEN`, or `--debug-user` in isolated local development when debug headers are enabled).

### External sync and read-only SQL boundaries

- **Composite-watermark batch sync.** The sync endpoint pages source tables by `(watermark, *primary_key)` so rows sharing identical timestamps are never skipped. New `database` sources pack up to 200 rows per batch document while preserving per-row parent chunks and primary-key locators; legacy single-row sources keep their existing document IDs unless re-imported into a new source.
- **Deletion reconciliation.** Passing `reconcile_deleted: true` compares the final page against a read-only snapshot of up to 200,000 primary keys, drops deleted rows from updated batches, and tombstones empty batches.
- **AST SQL gateway and revocation checks.** Online queries must parse as a single allowlisted `SELECT` and execute inside a read-only transaction capped at a 5-second source timeout, 200 rows, and 4 MiB. Audit logs replace literal values with placeholders for permitted queries and store SHA-256 summaries for rejected inputs. Deleting a source or connection cancels in-flight sync jobs in the same transaction; slow external probes and queries release main-pool connections during network I/O and reverify connection `revision` before returning results.
- **Network and TLS policy.** Private database subnets require explicit allowlisting in `VRAG_EXTERNAL_DB_CIDRS`, and production connections enforce TLS verification with least-privilege read-only database accounts. The Agent web reader requires public DNS resolution and HTTPS; if a local proxy maps public domains to reserved IPs, run delivery checks on a network returning public addresses.

## Verification

From `backend/`, run linting, formatting, migration checks, and tests:

```sh
uv run ruff check
uv run ruff format --check
uv run alembic check
uv run pytest
```

Set `VRAG_TEST_DATABASE_URL` and `VRAG_TEST_QDRANT_URL` to run live PostgreSQL and Qdrant integration suites, and optionally set `VRAG_TEST_POSTGRES_DSN` or `VRAG_TEST_MYSQL_DSN` to disposable databases for external dialect tests. Test suites inject deterministic OpenAI-compatible embeddings and completions; configure real model providers in production.
