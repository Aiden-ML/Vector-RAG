# Guided Vector RAG Demo

[简体中文](README.md) · **English**

Start the stack with [Run the local demo](../README.en.md#run-the-local-demo), register a local demo account, and walk through the workflows below using the disposable fixtures in this directory (both the order database and SAP service serve synthetic data):

| Step | Action | Expected outcome |
| --- | --- | --- |
| 1. Account and recovery | Register and sign in at `http://127.0.0.1:3080`. Configure an authenticator app or three recovery questions under **Settings → Account → Security**, then sign out and exercise **Forgot password**. | The workspace loads normally, and account recovery verifies identity before revealing the password-reset form. |
| 2. Model catalog and chat | Add an OpenAI-compatible provider under **Settings → Models** (`http://demo-model:18990/v1`, key `vector-demo-model`), test connectivity, set `vector-demo-chat` as default, and send a prompt. | The connection test discovers the demo model and chat streams a response. Swap in a real provider whenever you want to evaluate live generation quality. |
| 3. Knowledge base and citations | Create a knowledge base, upload [`order-policy.md`](fixtures/order-policy.md), and wait for `published` status. Attach it in chat and ask `What approval is required for SO-1042?` | Retrieval surfaces the USD 1,000 finance-approval threshold and attaches an inline citation you can open to inspect the passage. |
| 4. Read-only database | Connect the sample PostgreSQL instance below, allowlist `public.orders`, probe its schema, trigger a sync, and query `SELECT order_id, status, amount_usd FROM public.orders WHERE order_id = 'SO-1042'`. | Returns one matching row with status `awaiting_approval` and amount `1200.00` USD. |
| 5. Agent and skill | Bind both the knowledge base and database in Vector Agent, enable the built-in `sql-analytics` Skill, and ask `Look up SO-1042 in the database and find the approval policy.` | One turn combines SQL lookup and policy retrieval, displaying tool steps, SQL receipts, and citations. See [`order-review`](skills/order-review/SKILL.md) as a custom Skill template. |
| 6. SAP MCP tool | Start a new turn with `/mcp:sap-demo Look up SO-1042` (or verify the MCP transport directly with the script below). | `get_sales_order` returns the synthetic order status and amount with read-only access to fixture data. |
| 7. Traces and experiments | Open **Evaluation Dashboard → Traces** to inspect the turn's spans, then add the `SO-1042` prompt and expected answer under **Datasets and Experiments** and run an evaluator. | Spans capture each pipeline stage; attaching an active evaluator (with valid credentials for LLM judges) produces per-example scores. |
| 8. Evaluation assistant | Pick an evaluation project and select a model from the shared catalog. Send `List evaluation tools` to the demo model (or ask your own model to diagnose project traces). | The demo model invokes the evaluation tool catalog; external web browsing depends on the chosen model transport. |
| 9. External metrics relay | Sign in as an account authorized to manage external connections, configure region and project keys in the dashboard, test connectivity, and run a chat turn. | With the [external metrics relay](../docs/environment.en.md#enable-external-metrics-export) enabled, latency and count metrics export externally while full traces stay in the internal dashboard. |

## Connect the example database

Inside Compose, the sample database runs at `demo-orders:5432/vector_orders` with read-only user `vector_example_read` (password in [`orders.sql`](fixtures/orders.sql)). On startup, `demo-orders` writes its TLS certificate to `backend/external-db-certs/demo-orders.crt`, and `examples/configure.py` sets `PGSSLROOTCERT` inside the API and worker containers. For environments generated before TLS was added, set `PGSSLROOTCERT=/etc/vector/external-db-certs/demo-orders.crt` in `backend/.env` and recreate `demo-orders`.

Allowlist the Compose subnet in `VRAG_EXTERNAL_DB_CIDRS` inside `backend/.env`, then recreate the API and worker containers:

```sh
docker network inspect vector-rag_default --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'
docker compose --profile demo --profile app up -d --force-recreate api worker
```

Use `updated_at` as the incremental sync watermark. When running the Vector API directly on the host, connect to `127.0.0.1:55433` and point `PGSSLROOTCERT` to the absolute host path of `demo-orders.crt`.

Once running, verify database connectivity and sync end to end from `backend/`:

```sh
uv run python ../examples/check_orders.py
```

The script registers a disposable demo user, queries `SO-1042`, awaits the sync job, and cleans up the source and database connection before exiting (pass `--url` for a custom gateway port, or `--host 127.0.0.1:55433` when the API runs on the host).

## Check the SAP fixture directly

```sh
cd backend
uv sync --locked
uv run python ../examples/check_sap_mcp.py
```

The script opens a live MCP client session and calls the synthetic read-only tool. To verify Bearer authentication, export a temporary `VECTOR_DEMO_SAP_TOKEN` in one terminal and start `uv run python ../examples/sap_mcp.py` from `backend/`, then export the same token in a second terminal and run `check_sap_mcp.py`—confirming HTTP 401 without the token and a valid MCP call with it. Replace the fixture with an authorized SAP integration in production.

## Try the Agent web tool

Send `Read https://www.iana.org/help/example-domains` in Vector Agent. When DNS resolves the target to a permitted public IP and outbound HTTPS is reachable, the `vector_fetch_webpage` step reports the HTTP status code and extracted text length.

## Run the automated backend walkthrough

The standalone [backend demo](../backend/demo/README.en.md) runs API, worker, and local model/OTLP services as separate processes against PostgreSQL and Qdrant, exercising ingestion, sync, retrieval, Agent modes, and evaluation before writing an untracked JSON report.

## Run a regression through Vector

1. Open **Evaluation Hub → Datasets & experiments**. Enter questions, reference answers, and expected file paths, then save the dataset.
2. Select that dataset and start an evaluation. Vector's worker reads the frozen samples and stores scores and traces in PostgreSQL.
3. For a graph comparison, run the same RAG dataset with graph retrieval off and on. Open **Compare runs** and review Recall@K, ranking metrics, and p95 latency.
4. The equivalent authenticated endpoints are `POST /v1/eval/datasets`, `POST /v1/eval/datasets/{id}/runs`, and `GET /v1/eval/runs/{eval_id}`. The run endpoint accepts `use_graph: false` for the baseline and `use_graph: true` for graph retrieval.
