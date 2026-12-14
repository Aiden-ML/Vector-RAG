# Installation and Environment

[简体中文](environment.md) · **English**

## Requirements

- **Containerized deployment:** Docker Engine with Docker Compose v2.24 or later.
- **Demo setup and backend tests:** Python 3.12.
- **Frontend source build:** Node.js 24 and npm (use the `packageManager` version specified in `frontend/package.json`).

To evaluate the stack quickly on a clean checkout, follow the [local demo quick start](../README.en.md#run-the-local-demo). The Compose `app` profile starts the web gateway, MongoDB, Vector API, background worker, PostgreSQL, and Qdrant. Evaluation runs inside Vector API and the worker. The gateway and API bind to loopback ports `3080` and `8000` by default.

## Configure a standalone deployment

1. Copy `frontend/.env.example` to `frontend/.env` and `backend/.env.example` to `backend/.env`.
2. Configure independent signing and encryption keys:
   - Set `VRAG_JWT_SECRET` in the repository root `.env` so Compose injects the same shared key into both the gateway and Vector API.
   - Generate a Fernet key and assign it to `VRAG_FERNET_KEY` in `backend/.env`. Keep this key unchanged across restarts so the API can decrypt saved database DSNs and model credentials:

   ```sh
   python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
   ```

3. Set the 1024-dimensional embedding provider (`VRAG_EMBEDDING_BASE_URL`, `VRAG_EMBEDDING_API_KEY`, `VRAG_EMBEDDING_MODEL`) in `backend/.env`. Configure chat models under **Settings → Models** after signing in; if you also call standalone `/v1/rag/answer` routes, query rewriting, or LLM-judge batch evaluations directly, set `VRAG_LLM_*` in `backend/.env` as well.
4. Set `VRAG_ENVIRONMENT=production` and `VRAG_ALLOW_DEBUG_HEADER=false` in `backend/.env`.
5. If you customize the PostgreSQL password, set `VRAG_POSTGRES_PASSWORD` and `VRAG_CONTAINER_DATABASE_URL` (with URL-encoded credentials) in the root `.env`.
6. Start the stack: `docker compose --profile app up --build -d`.

Behind a reverse proxy, set `VECTOR_PUBLIC_URL` to the public HTTPS origin, route the web app and API through the same gateway, and keep database and vector store ports off public interfaces. Restrict `VRAG_EXTERNAL_DB_CIDRS` and `VRAG_WEB_ALLOWED_CIDRS` to required subnets. See [Maintenance and release](maintenance.en.md) for health checks and volume backups.

## Run a source build

1. **Start data stores.** Run PostgreSQL 16, Qdrant 1.16.3, and MongoDB on loopback. Create an empty `vector_rag` database and a user with schema-creation privileges. Point `VRAG_DATABASE_URL` and `VRAG_QDRANT_URL` in `backend/.env` to the host endpoints, alongside `VRAG_JWT_SECRET`, `VRAG_FERNET_KEY`, and `VRAG_EMBEDDING_*`.
2. **Install backend dependencies and migrate** (from `backend/`):

   ```sh
   uv sync --locked
   uv run alembic upgrade head
   ```

3. **Start the API and worker.** Run `uv run vector-api` and `uv run vector-worker` in two terminals from `backend/`, sharing the same `backend/.env`.
4. **Build and start the web gateway.** In `frontend/.env`, configure `MONGO_URI`, `VECTOR_API_URL`, the shared `VRAG_JWT_SECRET`, and the web keys listed below. From `frontend/`, run:

   ```sh
   npm ci
   npm run frontend
   npm run backend
   ```

The gateway listens on port `3080` by default and serves the compiled frontend bundle directly. Run the [host browser check](../tests/delivery/README.en.md#browser-check-on-a-host-installation) to verify the installation end to end.

## Run BGE-M3 hybrid retrieval locally

Run `uv sync --extra bge-m3` from `backend`. Set `VRAG_BGE_M3_MODEL_PATH` to the directory containing `model.onnx`, `model.onnx.data`, and `tokenizer.json` from one export. Both the API and worker use dense_vecs and pair it with BM25. Migrate vector_chunks_m3 to vector_chunks_m3_bm25 before switching.

For an existing knowledge base, stop the old API and worker, then run `uv run --extra bge-m3 vector-migrate-index` in `backend` with the new configuration before restarting either process. The migration encodes the previously indexed chunk text and retains the original collection. After the switch, new writes go to the new collection. Republish affected documents if you need semantic lookup for existing graph entities with the new encoder.

Point `VRAG_RERANK_BASE_URL` and `VRAG_RERANK_API_KEY` to your running rerank endpoint. The default model is the lightweight local `Qwen/Qwen3-Reranker-0.6B`. The client automatically supports both OpenAI/Jina `/rerank` and Alibaba Cloud DashScope `/text-rerank` (e.g., `qwen3.7-text-rerank`). Signed-in users can also configure, discover, probe, and hot-swap external cloud rerankers per account under **Settings → Models → Reranker**, or reset to the local default with one click. Set `use_rerank` on searches that need it. Each API process allows one rerank request at a time by default (`VRAG_RERANK_CONCURRENCY` accepts 1 or 2). The local verifier supports general-purpose multilingual 3-class NLI models (such as `mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`) as well as Longformer checkpoints, and processes one request at a time.

Set `VRAG_RERANK_ABSTENTION_THRESHOLD` to a finite score to reject the whole result set when the best reranked passage falls below it. Equality passes. This check applies only to requests with reranking enabled. The default is off. A low score produces `below_rerank_threshold` and no evidence. A reranking outage returns HTTP 503. The separate request field `min_score` filters individual passages.

Calibrate on labeled queries held apart from evaluation. To limit false rejections to 5 out of 100 answerable calibration queries, sort their best scores in ascending order and use the sixth. Check false rejections and the fraction of insufficient queries blocked on held-out data. Recalibrate after changing the corpus, model or score normalization. Relevance alone cannot establish that a passage answers a question.

## Build a graph during document ingestion

Set `VRAG_LLM_*` in `backend/.env` to a model that supports JSON mode, set `VRAG_GRAPH_EXTRACTION_ENABLED=true`, and restart the worker. When processing a new document version, the worker sends its chunks to that model, checks the cited excerpts against the source, and stores the relationships in PostgreSQL with their document version and chunk. Use the `hybrid_graph` retrieval mode to query published relationships. Reingest previously published documents as new versions to trigger extraction. If a batch fails, the text index can still publish, and the ingestion report records the failure.

Uploading changed content at the same path in a knowledge base creates a new version. Once it is published, retrieval uses its chunks and relationships, while previous versions remain in the document history. Deleting a document or knowledge base hides its evidence from retrieval immediately. A background cleanup job then removes its vectors and relationships.

Set `config.graph_ontology.relations` on a knowledge base to declare each predicate's `subject_type` and `object_type`. The worker applies these constraints and stores relation direction, source quotations, and qualifiers grounded in the text. A separate collection in the same Qdrant instance indexes entity names and aliases. Set `VRAG_GRAPH_QUERY_GROUNDING_ENABLED=true` to extract concepts for semantic seed matching when a query lacks a recognizable identifier or alias.

Use `mode: "graph"` on `POST /v1/rag/search` to evaluate graph paths by themselves. Set `seed_types`, `predicates_by_hop`, and traversal `direction` through `graph_options`. In hybrid mode, `candidate_k` reserves text candidates and `graph_candidate_k` limits additional graph candidates.

## Enable external metrics export

Each deployment supports one external metrics relay destination:
- **Host installation:** Set `VRAG_LANGFUSE_RELAY_ENDPOINT=http://127.0.0.1:3080/internal/vector/langfuse/v1/traces` in `backend/.env`.
- **Compose deployment:** Set `VRAG_CONTAINER_LANGFUSE_RELAY_ENDPOINT=http://web:3080/internal/vector/langfuse/v1/traces` in the root `.env` (populated automatically by `examples/configure.py`).

Restart the API and worker, sign in as an administrator permitted to manage external connections, and save the project keys in the Evaluation Dashboard. The gateway exports run latencies, statuses, and counts over OpenTelemetry while omitting prompt and response text; complete traces remain in the internal evaluation service. The relay requires the shared `VRAG_JWT_SECRET` and is skipped in tenant-routed deployments.

## Key settings

| Setting | Purpose |
| --- | --- |
| `JWT_SECRET`, `JWT_REFRESH_SECRET` | Web login and refresh-token signing keys in `frontend/.env` |
| `CREDS_KEY`, `CREDS_IV` | Web credential encryption key and IV in `frontend/.env` |
| `VRAG_JWT_SECRET` | Shared HS256 signing key between the web gateway and Vector API |
| `VRAG_FERNET_KEY` | Fernet key encrypting external database DSNs and saved model API keys |
| `VRAG_EMBEDDING_BASE_URL`, `VRAG_EMBEDDING_API_KEY`, `VRAG_EMBEDDING_MODEL` | OpenAI-compatible 1024-dimensional embedding provider settings |
| `VRAG_RERANK_BASE_URL`, `VRAG_RERANK_API_KEY`, `VRAG_RERANK_MODEL` | Default server-side reranker settings (`Qwen/Qwen3-Reranker-0.6B` by default; supports OpenAI/Jina and DashScope protocols) |
| `VRAG_RERANK_ABSTENTION_THRESHOLD` | Stage-1 reranker abstention threshold; abstains when Top-1 score falls below it (calibrated safe zone `0.35–0.50`, recommended `0.45`) |
| `VRAG_FACT_MODEL_PATH`, `VRAG_FACT_MODEL_DEVICE` | Local fact verifier folder and device (supports multilingual 3-class NLI models and Longformer checkpoints) |
| `VRAG_EXTERNAL_DB_CIDRS`, `VRAG_WEB_ALLOWED_CIDRS` | Explicit subnet allowlists for external databases and Agent webpage fetches |

Store secrets in untracked `.env` files or a secret manager. `examples/configure.py` exits without modifying existing environment files.

## Enable local fact verification after reranking

From `backend`, run `uv sync --locked --extra fact-verifier` (add `--extra bge-m3` if you also run local embeddings). See the [third-party notes](third-party.en.md) for model provenance.

`VRAG_FACT_MODEL_PATH` automatically detects two local model layouts from `config.json`:

- **General-purpose multilingual 3-class NLI models (recommended for enterprise docs):** Point directly to a local directory containing `config.json`, `tokenizer.json`, and `model.safetensors` (for example `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`). No conversion script is required. Inference runs passage-level classification with a `0.50` confidence floor, then scores sentences only for non-abstention passages.
- **Longformer joint checkpoints:** Convert a trusted checkpoint into safe tensors first:

```sh
uv run --extra fact-verifier python scripts/prepare_fact_model.py /models/claims.ckpt /models/encoder /models/fact-verifier
```

Set `VRAG_FACT_MODEL_PATH=/models/fact-verifier` and restart the API. CPU is the default; set `VRAG_FACT_MODEL_DEVICE=cuda` when a compatible GPU is available. Weights load lazily on first request without accessing remote hubs. Remove the setting and restart to restore the previous flow.

For native startup from `backend/`, you can keep the verifier path in `.env.fact-verifier`. The main `.env` and process variables take precedence. The standard demo image omits the optional model dependencies and weights. Check `/v1/rag/capabilities` for the configured model and verify `rerank_applied` in a real search trace.

Use a declarative statement for `verify_claim`. The verifier checks up to ten authorized passages separately. The answer model sees selected sentences scoring at least 0.5 from the most confident decisive source. Missing evidence, conflicting sources or disagreement lead to abstention. Inputs over 4096 tokens per passage and model failures return distinct errors.

Open questions use the selected language model to propose up to three claims from visible text. The final response contains selected quotes and citations. The Agent receives filtered knowledge excerpts and checks its answer before publication. Evaluate each target domain and language separately.
