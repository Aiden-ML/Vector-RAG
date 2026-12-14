# Vector architecture

English · [简体中文](ARCHITECTURE.md)

A document moves through ingestion, indexing, publication, retrieval, and citation checks before it appears in an answer. The data platform keeps its version and provenance. The retrieval pipeline ranks the documents, and Vector Agent combines retrieved evidence with tool results. The evaluation platform records each turn and can replay the same set of questions.

If you are investigating an answer, start with [Retrieval and answers](#retrieval-and-answers) and [Agent](#agent). To compare the results of a change, start with [internal regression](#internal-regression-and-external-metrics).

## Code entry points

| Area | Entry point | Responsibility |
| --- | --- | --- |
| Ingestion and publication | [Worker](../src/vector_rag/worker.py) | Claim jobs, publish versions, and retry failures |
| Database access | [Sync](../src/vector_rag/db_sync.py) · [Read-only SQL](../src/vector_rag/sql_gateway.py) | Read external rows, track checkpoints and lineage, and validate and bound queries |
| Retrieval | [Retrieval module](../src/vector_rag/rag/) | Retrieve candidates, verify versions, and rank results |
| Conversation | [Agent module](../src/vector_rag/agent/) | Prepare context, invoke tools, and persist results |
| Evaluation | [Evaluation module](../src/vector_rag/eval_center/) | Pin dataset versions, queue runs, and record scores |
| Evaluation service | [Source build](../phoenix-evaluation/Dockerfile) · [Vector assistant extension](../phoenix-evaluation/src/phoenix/server/vector_assistant.py) | Serve the internal dashboard and evaluation API and route assistant calls through the account's shared model settings |

## Startup

From `backend/`, start the developer dependencies with `docker compose up -d --wait`. PostgreSQL, Qdrant, and the evaluation service use loopback ports 55432, 56333, and 6006. Copy `.env.example` to `.env`, install with `uv sync --locked`, and supply the OpenAI-compatible 1024-dimensional embedding settings in `VRAG_EMBEDDING_*`.

```sh
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
uv run alembic upgrade head
```

Store the generated key in `VRAG_FERNET_KEY`. Start `uv run vector-api` and `uv run vector-worker` separately. They share PostgreSQL, Qdrant, and the originals directory. The API defaults to `127.0.0.1:8000` with OpenAPI at `/docs`. With `docker compose --profile app up -d --build`, migrations complete before the non-root API and Worker start.

The gateway checks evaluation service readiness when the dashboard opens. The service migrates its database on startup. Back up the `phoenixdata` volume before upgrading, test migrations on a copy, and use the pre-upgrade backup when rolling back. See the [environment guide](../../docs/environment.en.md) for host routing, collector configuration, authenticated deployment, and assistant model routing. The assistant keeps its conversation in the evaluation service and selects from the account's shared Vector model list. The Vector API accesses provider credentials.

External database probes, queries, and sync jobs open connections for each operation. Agent turns open the explicitly selected MCP sessions and close them at the end. The external host manages the MCP process. The web gateway MCP configuration supports `startup: false` to skip startup probing.

`/health/live` checks the API process. `/health/ready` and `/health` check PostgreSQL and Qdrant, returning HTTP 503 when unavailable. Prometheus can read unlabeled counts from `/metrics` using the Bearer token configured in `VRAG_METRICS_TOKEN`. Container connections use `VRAG_CONTAINER_DATABASE_URL` and `VRAG_CONTAINER_QDRANT_URL`.

Production disables the debug header. Set `VRAG_JWT_SECRET`, `VRAG_JWT_ISSUER`, and `VRAG_JWT_AUDIENCE`. HS256 tokens require `sub`, `exp`, `iss`, and `aud`. The subject accepts at most 128 letters, digits, underscores, or hyphens. Development or test deployments can explicitly enable `VRAG_ALLOW_DEBUG_HEADER` to use `X-User-ID`. The API always validates a supplied Bearer token.

## Storage and publishing

| Store | Contents |
| --- | --- |
| PostgreSQL 16, `vector_rag` | Sources, encrypted external connections, cached schemas, versions, cleaning reports, parent and child index metadata, `staged_rows`, `watermarks`, job state, and SQL audit records |
| Qdrant, `enterprise_chunks` | 1024-dimensional cosine `dense` vectors and `bm25` sparse vectors. Payload indexes cover user, document, version, status, and active flag |
| Originals at `./data/originals` | Immutable originals addressed by `{user_id}/{sha256}`. Windows preserves case-sensitive identities through reversible directory names |

An advisory lock serializes version allocation by owner, source, and logical path. Uploads record the original, version, and indexing job in one transaction. With exact deduplication enabled, an upload matching the latest version's hash returns that version. Rebuilds always allocate a new version.

Workers claim jobs with `FOR UPDATE SKIP LOCKED`, increment a fencing token, and renew the lease. A document lock orders Qdrant writes, publishing, and deletion. Indexing writes hidden children and records cleaning, lineage, and the publishing job in PostgreSQL. Publishing activates new Qdrant children, commits PostgreSQL's active version, then cleans the old flags. Retrieval uses the PostgreSQL active version to filter overlapping or stale vector results. Soft deletion first records the tombstone and cancels outstanding jobs, then schedules vector cleanup.

Cleaning records applied rules, counts, and rejection reasons. Markdown preserves headings and code blocks, source parents preserve AST symbols, and PDF locators preserve physical page numbers from the text layer. Invalid, empty, oversized, and low-quality inputs retain their originals and rejection records. Parent and child text is redacted. The system reuses vectors across versions when redacted text and embedding configuration match, and deduplicates repeated inputs within a version.

Batch writes check the lease and document state. A session-level document lock preserves ordering across Qdrant calls after the PostgreSQL transaction is committed. Each worker needs database connections for the job and lease renewal. Final indexing failure schedules a retryable cleanup for the partial version. For historical key markers, `uv run vector-redact-index` reports counts. Its explicit `--apply` option quarantines affected versions and schedules vector cleanup. Rebuild quarantined active documents from their saved originals.

## Retrieval and answers

The retrieval pipeline in `src/vector_rag/rag/` exposes Vector response contracts and has four stages:

1. `VectorQueryRewriter` uses the optional OpenAI-compatible LLM and retains the original query with a warning on failure.
2. `VectorQdrantHybridRetriever` uses [EmbeddingClient and SparseEncoder](../src/vector_rag/core/embeddings.py). It pushes user, published, active and requested source filters to Qdrant. It supports hybrid reciprocal rank fusion (RRF), dense, and sparse modes.
3. `VectorVisibilityHydrator` uses [PostgreSQL visibility](../src/vector_rag/core/visibility.py) to remove stale, deleted, or unpublished results and retrieve parent text and locators in bulk.
4. `VectorReranker` optionally calls a compatible rerank service. On failure it retains retrieval order and returns a warning. The pipeline applies `min_score` and `top_k`.

The answer layer returns `insufficient_evidence` when there are no visible results. Otherwise it requires inline references such as `[ref:E1]`. Missing or invented references cause a partial response with warnings.

| Route | Purpose |
| --- | --- |
| `GET /v1/rag/capabilities` | Current model capabilities, retrieval modes, and pipeline information |
| `POST /v1/rag/search` | Ranked results with reference IDs, parent text, locators, and timings |
| `POST /v1/rag/answer` | Synchronous answer and citation checks |
| `POST /v1/rag/answer/stream` | SSE events for evidence, answer deltas, and verified results |

## Agent

Sessions, memory, and approvals live in the `vector_agent` schema. The main PostgreSQL queue handles both asynchronous memory extraction and long-running Agent tasks. It provides lease renewal, fencing, status polling, and cancellation.

Tools include retrieval, schema lookup, read-only SQL, workspace tree and file operations, public webpage reading, and delegation to knowledge, data, and report subagents. Delegates share the turn's evidence ledger. Knowledge files are read-only and generated artifacts remain within the account's workspace. Modes are `auto`, `rag_first`, `sql_first`, `plan`, and `goal`. Plan can save read-only findings and request approval before execution. Goal runs iterative checks.

Permission modes are `ask_every`, `default`, `auto`, and `full_auto`. The Agent runtime supplies approval state and continuation, prompt-injection and PII safeguards, and optional tool-result compression through `VRAG_AGENT_COMPRESS_TOOL_RESULTS`. SQL, ownership, workspace, and network checks apply in all modes.

Vector Agent loads local skills, opens configured external MCP sessions on demand, and exposes Vector tools through `uv run vector-mcp`. An optional `uv run vector-agent-os` on port 7777 exposes `vector-assistant` and `vector-team`.

| Route | Purpose |
| --- | --- |
| `GET /v1/agent/capabilities`, `/skills`, `/permissions` | Discover tools, configured resources, and approval policy |
| `POST /v1/agent/chat`, `/chat/stream` | Run persistent turns or stream tool and approval events |
| `POST /v1/agent/runs/{run_id}/continue` | Resume after an approval decision |
| `POST/GET /v1/agent/tasks`, `GET/DELETE /v1/agent/tasks/{id}` | Queue, list, inspect, or cancel background tasks |
| `GET /v1/agent/workspace/tree`, `GET/PUT/DELETE /v1/agent/workspace/file` | Browse workspaces and manage authorized artifacts |
| `GET /v1/agent/sessions`, `GET/DELETE /v1/agent/sessions/{id}` | List, read, and delete owned sessions |
| `GET/POST /v1/agent/memories`, `DELETE /v1/agent/memories/{id}` | Read, write, and delete owned long-term memory |

## Evaluation and observability

Vector implements dataset version selection, queued execution of its own Agent workflows, and Vector-specific scoring. The evaluation service provides the trace, dataset, and experiment surfaces.

The evaluation layer in `src/vector_rag/eval_center/` records traces and evaluation runs in PostgreSQL. It captures child spans from query rewriting through embedding, retrieval, visibility hydration, reranking, generation, and tool and citation checks. It computes citation accuracy, context coverage, retrieval hits, and aggregate scores. Configure `VRAG_PHOENIX_COLLECTOR_ENDPOINT` to export trace spans using OTLP.

Batch evaluation scores retrieval rank, answer similarity, refusal behavior, and safety. It can also use a model to judge faithfulness, relevance, context precision, and context recall. Runs can execute synchronously or through the PostgreSQL queue. A quality gate can publish a candidate or schedule cleanup.

| Route | Purpose |
| --- | --- |
| `GET /v1/eval/capabilities` | Available evaluation metrics and telemetry features |
| `GET /v1/eval/telemetry/summary`, `/traces`, `/traces/{id}` | Aggregate statistics, trace listings, and span details |
| `GET /v1/eval/telemetry/stream` | SSE snapshot and subsequent trace events |
| `POST/GET /v1/eval/runs`, `GET /v1/eval/runs/{eval_id}` | Start, list, and inspect runs |
| `GET /v1/eval/compare?run_a=...&run_b=...` | Compare metrics and latency |
| `POST /v1/eval/versions/{doc_id}/{version}/gate` | Evaluate a document version awaiting publication |

### Internal regression and external metrics

Share the evaluation service settings across the API and Worker. Configure `VRAG_PHOENIX_API_URL`, the optional `VRAG_PHOENIX_API_KEY`, `VRAG_PHOENIX_EVAL_DATASET_ID`, and `VRAG_PHOENIX_EVAL_OWNER`. Apply migrations before upgrading. Shared deployments need access controls on the evaluation service because experiments contain answers.

A dataset example stores `input.question` and `output.expected_answer`. Refusal tests use `metadata.expect_refusal=true`. An authorized request pins the dataset version, the Worker runs the Agent, and the evaluation service stores outputs and scores. Vector stores job state and the experiment ID for retries. See the [regression walkthrough](../../examples/README.en.md#run-a-regression-through-vector).

The [optional metrics relay](../../docs/environment.en.md#enable-external-metrics-export) uses the dashboard's saved connection to send run timing, status, and counts. The evaluation service continues to provide full traces and internal regression experiments.

## Data-to-retrieval contract

- Versions normally move from `pending` to `processing` to `published`. With `VRAG_EVALUATION_ENABLED` and `VRAG_EVALUATION_TOKEN` configured, candidates enter `evaluating`. Submit the evaluation ID and result to `POST /v1/data/documents/{id}/versions/{version}/evaluation` with owner credentials and `X-Evaluation-Token`. Approval schedules publication. Rejection retains the old active version and cleans up candidate vectors.
- Parent and child identifiers are deterministic. A child UUIDv5 is derived from user, document, version, and zero-based chunk position.
- Payloads include owner, source and document IDs, version, active flag, status, parent and child IDs, redacted content, content hash, and locator. Locators include file, heading, page, and one-based line ranges.
- The lineage API returns sources, original hashes, version, reports, parent and child records, and collection details. Database assets also record connection version, source table, and row-identity hash.

## Data API

The prefix is `/v1/data`. Errors return `code`, `message`, and `request_id`. Lists paginate with `offset` and `limit`, defaulting to 50 items. Supported lists can return `items` and `total` with `include_total=true`.

| Route | Purpose |
| --- | --- |
| `/sources`, `/sources/{id}` | Manage file, code, and database sources |
| `POST /sources/{id}/documents` | Multipart upload with optional relative path and deduplication |
| `/documents`, `/documents/{id}/versions` | List documents and versions, with document filters by source, type, status, and keyword |
| `/documents/{id}/versions/{version}/cleaning-report`, `/lineage`, `/parents/{parent_id}` | Inspect cleaning, provenance, locators, and authorized parent chunks |
| `POST /documents/{id}/rebuild`, `DELETE /documents/{id}` | Rebuild from the saved original or soft-delete |
| `/jobs/{id}`, `POST /jobs/{id}/retry` | Inspect jobs and retry eligible failures |
| `/db-connections`, `/db-connections/{id}` | Manage connections with a write-only DSN |
| `/db-connections/{id}/schema`, `POST /db-connections/{id}/probe` | Read the cached schema or probe the database. Use `?refresh=true` to refresh |
| `POST /db-connections/{id}/sync`, `POST /db-connections/{id}/query` | Schedule incremental sync or execute a read-only query |
| `/dashboard/overview`, `/dashboard/jobs` | Inspect assets, jobs, cleaning, embedding savings, and recent SQL activity |

Use `uv run vector-import` for local directory imports. Supply a production JWT using the process environment variable `VRAG_IMPORT_TOKEN`. In an isolated development setup, use `--debug-user` only when the debug header has been explicitly enabled.

The sync endpoint accepts the database source ID, schema, and table. It pages with primary key and watermark, including rows that share a watermark. New sources group up to 200 rows per indexed document, retaining per-row locators. Earlier row-indexed sources retain IDs. Create a new source to change layout.

With `reconcile_deleted: true`, the final page checks a read-only snapshot of up to 200,000 primary keys. Missing rows are removed from the candidate batch and empty batches are tombstoned. Queries use source privileges, an allowlist, and read-only sessions. They are limited to a five-second source timeout, 200 rows, and 4 MiB. Audit records replace permitted literals with placeholders and summarize rejected inputs. Connection deletion and source deletion cancel sync jobs. Schema probes and queries recheck the connection revision before returning.

Configure private database network ranges only for intended external databases. Production connections use TLS and certificate verification. MySQL validates the certificate against the authorized resolved IP. Restrict production accounts to the necessary tables.

The Agent web tool needs public DNS resolution and HTTPS for the delivery check. If a local proxy resolves a public site to a reserved address, use a network that returns the target's public address for the check.

## Verification

Run `uv run ruff check`, `uv run ruff format --check`, `uv run alembic check`, and `uv run pytest`. Real integration tests use temporary PostgreSQL schemas and independent Qdrant records. Use `VRAG_TEST_DATABASE_URL`, `VRAG_TEST_QDRANT_URL`, and optional disposable external `VRAG_TEST_POSTGRES_DSN` or `VRAG_TEST_MYSQL_DSN` values. External fixture tests create and remove temporary tables. Tests inject OpenAI-compatible responses. Configure a real embedding service in production.
