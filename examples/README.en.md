# Guided Vector RAG Demo

[简体中文](README.md) · **English**

Start the stack with [Run the local demo](../README.en.md#run-the-local-demo), register a local demo account, and walk through the workflows below using the disposable fixtures in this directory (both the order database and SAP service serve synthetic data):

| Step | Action | Expected outcome |
| --- | --- | --- |
| 1. Account and recovery | Register and sign in at `http://127.0.0.1:3080`. Configure an authenticator app or three recovery questions under **Settings → Account → Security**, then sign out and exercise **Forgot password**. | The workspace loads normally, and account recovery verifies identity before revealing the password-reset form. |
| 2. Model catalog and chat | Add an OpenAI-compatible provider under **Settings → Models** (`http://demo-model:18990/v1`, key `vector-demo-model`), test connectivity, set `vector-demo-chat` as default, and send a prompt. | The connection test discovers the demo model and chat streams a response. Swap in a real provider whenever you want to evaluate live generation quality. |
| Scope | The [stub](../backend/demo/demo_model_gateway.py) uses keywords and scripted replies. Attach one source at a time for steps 3 and 4 and disable SAP. | Check tool results. Use a real model to assess language understanding, streaming and answer quality. |
| 3. Documents | Publish the [policy](fixtures/order-policy.md), attach the collection and ask `Find the finance approval policy in the knowledge base.` | Check the retrieved clause for “over USD 1,000”. For a resolved citation open the original under the answer. |
| 4. Read-only query | Connect the example database below, allow only `public.orders` and ask `Look up SO-1042 in the database.` | Compare USD 1200.00 and `awaiting_approval` with the SQL below. Sync is optional. |
| 5. Optional cross-source check | With a real model and both sources attached, ask whether the order exceeds the threshold. See the [skill](skills/order-review/SKILL.md). | Check amount and policy separately. Mark the conclusion unverified if either is missing. |
| 6. SAP MCP tool | Start a new turn with `/mcp:sap-demo Look up SO-1042` (or verify the MCP transport directly with the script below). | `get_sales_order` returns the synthetic order status and amount with read-only access to fixture data. |
| 7. Tracing | Locate the request by time in `vector-rag`. | Inspect recorded steps and errors. Check evaluator bindings and scores separately. |
| 8. Assistant | Open the assistant, select a model, send a question and click the assistant button again. | Verify the reply and sidebar collapse. |
| 9. Optional monitoring | Configure Langfuse in settings as an administrator and enable the [relay](../docs/environment.en.md). | Check duration and call counts for a new request. |

## Connect the example database

```sql
SELECT order_id, status, amount_usd FROM public.orders WHERE order_id = 'SO-1042';
```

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

Phoenix manages its own datasets and experiments. Use authenticated Vector requests below with Vector dataset IDs.
1. Save questions and reference answers with `POST /v1/eval/datasets`.
2. Submit `POST /v1/eval/datasets/{dataset_id}/runs` with a running worker.
3. Inspect `GET /v1/eval/runs/{eval_id}`. Hold samples and corpus versions constant and examine both gains and regressions per question.
