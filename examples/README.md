# Guided Vector RAG demo

English · [简体中文](README.zh-CN.md)

Start the demo with the [root quick start](../README.md#english). Use a new local account and the fixtures in this directory. The database and SAP fixture contain fictional data.

| Step | Action | Expected result |
| --- | --- | --- |
| 1. Account | At `http://127.0.0.1:3080`, register and sign in with a local demo account. In Account → Security, set up an authenticator or three recovery questions. Use Forgot password with the demo account. | Workspace opens. Recovery verifies identity before it shows the new-password page. |
| 2. Chat | Add an OpenAI-compatible model in Settings → Models. Use base URL `http://demo-model:18990/v1` and fixture key `vector-demo-model`. Test the connection, select `vector-demo-chat`, and set it as the default. Ask a short question. | The connection test lists the demo model, and the composer streams a response from it. A real provider can replace the fixture for a model-quality demonstration. |
| 3. Knowledge base | Create a knowledge base, upload [order-policy.md](fixtures/order-policy.md), and wait for indexing. Attach the knowledge base and ask “What approval is required for SO-1042?” | Retrieval finds the USD 1,000 rule and the answer can cite the source. Inspect the retrieved document and citation. |
| 4. Database | Add the PostgreSQL example connection and select `public.orders`. Probe schema, start a sync, and query `SELECT order_id, status, amount_usd FROM public.orders WHERE order_id = 'SO-1042'`. | The source exposes one matching order, with status `awaiting_approval` and amount USD 1,200. |
| 5. Agent and skill | Open the Vector Agent workspace and bind the demo knowledge base and database. Select the built-in `sql-analytics` Skill. Ask “Look up SO-1042 in the database and find the approval policy.” | Inspect the selected assets, tool steps, and citations. Use [order-review](skills/order-review/SKILL.md) as a template for an additional Skill. |
| 6. SAP MCP | Start a new Agent turn with `/mcp:sap-demo Look up SO-1042`. To check just the fixture protocol, run the script below. | The tool `get_sales_order` returns the synthetic order status and amount. The fixture has read-only access to synthetic data. |
| 7. Evaluation dashboard | Open Evaluation Dashboard → Traces after running chat and retrieval. Open a trace and inspect spans. In Datasets and Experiments, add the SO-1042 question with its expected answer. Open Evaluators to attach a suitable evaluator and run an experiment. | Traces show application work. A scored experiment requires a configured evaluator and, for model judges, a working model credential. |
| 8. Evaluation assistant | Select the evaluation project and the same model from the shared model picker. For the fixture, ask “List evaluation tools” and inspect the tool event. With your own model, use a trace-analysis draft on the current project. | The fixture requests the evaluation service tool catalog. Native web access requires the selected model transport to provide a web capability. |
| 9. External connection | Sign in with an account permitted to manage the external connection. Set the region and project credentials in the evaluation dashboard, save, run the connection test, and start a new chat. | With the [metrics relay](../docs/environment.md#enable-external-metrics-export) enabled, check the new run's timing and counts in the external monitoring service. Check its full trace in the evaluation service. |

## Connect the example database

The Compose database is `demo-orders:5432/vector_orders`. Use the read-only user `vector_example_read` and example password from [orders.sql](fixtures/orders.sql). The fixture publishes its TLS certificate to `backend/external-db-certs/demo-orders.crt` at startup. The generated demo environment sets `PGSSLROOTCERT` to the path inside the API and worker containers. If you created the demo environment before TLS was added, set `PGSSLROOTCERT=/etc/vector/external-db-certs/demo-orders.crt` in `backend/.env` and recreate `demo-orders`.

Allow the Compose network CIDR in `VRAG_EXTERNAL_DB_CIDRS` in `backend/.env`. Recreate the API and worker before probing. Find the CIDR with:

```sh
docker network inspect vector-rag_default --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'
docker compose --profile demo --profile app up -d --force-recreate api worker
```

Use `updated_at` for the sync cursor. For an API running outside Compose, connect to `127.0.0.1:55433` and set `PGSSLROOTCERT` to the absolute path of the generated certificate in the host environment.

Run the automated database check from `backend/` after you configure the network and start the demo:

```sh
uv run python ../examples/check_orders.py
```

The check creates a temporary demo account, verifies order SO-1042, and waits for the sync job. It archives the source and removes the database connection after the check. Add `--url` for a different gateway port. Add `--host 127.0.0.1:55433` when the API runs on the host.

## Check the SAP fixture directly

```sh
cd backend
uv sync --locked
uv run python ../examples/check_sap_mcp.py
```

The check opens a real MCP session and calls the synthetic read-only tool. To demonstrate authentication, set a temporary `VECTOR_DEMO_SAP_TOKEN` in a separate terminal and run `uv run python ../examples/sap_mcp.py` from `backend/`. Set the same token in the check terminal. It verifies HTTP 401 without the token and a successful MCP tool call with it. The packaged Agent walkthrough uses the internal fixture endpoint. For production, use an approved SAP integration and its authorized credentials.

## Try the Agent web tool

In the Vector Agent workspace, ask the demo model to read `https://www.iana.org/help/example-domains`. Inspect the `vector_fetch_webpage` step. The step reports the HTTP status and text length when DNS resolves the reference page to an allowed public address.

## Run the automated backend walkthrough

The [backend demo](../backend/demo/README.en.md) runs independently of the web demo. It exercises ingestion, sync, retrieval, Agent turns, evaluation, and trace collection against local PostgreSQL and Qdrant. It uses a deterministic model fixture and writes an ignored report.

## Run a regression through Vector

Create a dataset in Evaluation Hub with `input.question` and
`output.expected_answer` in each example. In the Vector API and worker
settings, set `VRAG_PHOENIX_API_URL`, `VRAG_PHOENIX_EVAL_DATASET_ID`, and
`VRAG_PHOENIX_EVAL_OWNER`. Set the owner to the Vector user ID of the test
account with a configured model. Restart the API and worker.

Use the test account's Vector bearer token in the `Authorization` header
for these requests.

1. Read `GET /v1/eval/phoenix/dataset` and copy its `version_id`.
2. Send `POST /v1/eval/runs` with
   `{"engine":"phoenix","dataset_version_id":"<version_id>"}`.
3. Read `GET /v1/eval/runs/<eval_id>` until the run finishes.
4. Open the dataset's experiments in Evaluation Hub. Use
   `phoenix.experiment_id` from the Vector run to identify the experiment.
   Inspect the task output and its `passed` and `citation_accuracy` scores.
