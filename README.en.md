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

**Vector RAG is a self-hosted workspace for asking questions about documents or querying a read-only business database.** Either source can be used on its own.

| Business question | How to investigate | How to check the answer |
| --- | --- | --- |
| Which version of the policy did the answer use? | Upload a revision and ask a question after publication. | Open the cited version below the answer and check the clause and its scope. |
| Yesterday’s spreadsheet is stale. What is the order status now? | Authorize the orders table and ask for a specific order. | Check the SQL reference and run the same read-only lookup to confirm the amount and status. |

A turn can use both tools when a rule needs to be compared with a record. Inspect the trace to see which tools ran. The system does not approve or release orders.

## What Vector adds

| Upstream capability | Vector work | Implementation |
| --- | --- | --- |
| LibreChat conversation UI and web gateway | Project history and tabs, account models, streamed drafts, verified replies and versioned originals | [Chat adapter](frontend/client/src/hooks/Chat/useVectorChat.ts) · [Originals](frontend/client/src/components/Chat/VectorOriginal.tsx) |
| Haystack pipelines and Qdrant search | Index revisions in the background, filter candidates by account and active version, check citations | [Retrieval](backend/src/vector_rag/rag/pipeline.py) · [Versions](backend/src/vector_rag/api_catalog.py) |
| Agno tool loop and SQLGlot parsing | Separate search and database tools, table and function allowlists, read-only transactions and result limits | [Tools](backend/src/vector_rag/agent/tools.py) · [SQL gateway](backend/src/vector_rag/sql_gateway.py) |
| Phoenix tracing, experiments, evaluators and assistant | Embed Tracing, Dashboards, Datasets & Experiments and Evaluators, delegate the selected account model to the assistant and export measured request and step timings | [Evaluation Hub](frontend/client/src/components/EvalHub/) · [Model delegation](backend/src/vector_rag/api_eval_assistant_model.py) |

See [architecture](backend/docs/ARCHITECTURE.en.md) for execution paths and storage, and [third-party notices](docs/third-party.en.md) for upstream versions and licenses.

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

The demo uses synthetic orders and a deterministic stub. Use it to check connectivity. For real questions, connect a suitable model and review which excerpts, query results and traces can leave the deployment.

## Walk through one order

**Documents.** Upload the [approval policy](examples/fixtures/order-policy.md) under Assets. After publication, ask `Find the finance approval policy in the knowledge base.` Check the phrase *over USD 1,000* in the original. It excludes orders exactly at the threshold.

**Database.** [Connect the fixture](examples/README.en.md#connect-the-example-database) and authorize `public.orders`. Ask `Look up SO-1042 in the database.` Check USD 1,200 and `awaiting_approval` against the query in the [verification script](examples/check_orders.py). The gateway caps results at 200 rows. Use aggregates for counts. A direct query does not require indexing the table.

**Inspect a turn.** In Evaluation Hub → Tracing, select `vector-rag` and inspect the tools that ran. Compare configurations on the same cases, including failures and cost. See [validation notes](tests/system/README.en.md).

Local checks cover functionality. Production concurrency, customer feedback and business question accuracy have not been established. A retrieval score on a public dataset cannot establish them.

## Documentation and layout

| Task | Guide |
| --- | --- |
| Deploy a standalone instance or run from source | [Installation and environment](docs/environment.en.md) |
| Configure models, connect data sources, or inspect traces | [User guide](docs/user-guide.en.md) |
| Review storage schemas, pipelines, and HTTP API routes | [Backend architecture](backend/docs/ARCHITECTURE.en.md) |
| Run health checks, back up volumes, or cut a release | [Maintenance and release](docs/maintenance.en.md) |
| Run unit, integration, system, and Compose delivery suites | [Test catalog](tests/README.en.md) |
| Review features, verification scope and external integrations | [Features and verification scope](docs/release-notes.en.md) |

Repository layout: [`frontend/`](frontend/) hosts the web application and gateway; [`backend/`](backend/) contains the Vector API, worker, ingestion pipeline, hybrid retrieval, Agent runtime, and evaluation services; [`examples/`](examples/) provides demo configuration and fixtures; [`tests/`](tests/) documents test suites and Compose acceptance checks.

[Contributing](CONTRIBUTING.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Security](SECURITY.md) · [Support](SUPPORT.md) · [Changelog](CHANGELOG.en.md)

Vector RAG code is released under the [MIT License](LICENSE). See [third-party notices](docs/third-party.en.md) for bundled component and font licenses.
