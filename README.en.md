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

<p align="center"><a href="https://github.com/Aiden-ML/Vector-RAG#readme">简体中文</a> · <strong>English</strong></p>

Vector RAG is a self-hosted AI workspace for answering questions that need both business data and documents. Ask an Agent whether an order can ship, for example, and it can look up the order in a read-only database, retrieve the relevant policy from a knowledge base, and show the sources behind its answer.

The same workflow gives you something to evaluate. Open a trace to see where a turn spent its time, then replay a versioned dataset to test a change to the model, retrieval, or Agent behavior.

## Run the local demo

Install Python 3.12 and Docker with Compose v2.24 or later. In a fresh checkout, run:

```sh
git clone https://github.com/Aiden-ML/Vector-RAG.git
cd Vector-RAG
python examples/configure.py
docker compose --profile demo --profile app up --build -d
```

The setup script creates local settings for the demo. If those files already exist, use a fresh checkout or follow the [installation guide](docs/environment.en.md) for your existing deployment.

Open [Vector RAG on port 3080](http://127.0.0.1:3080), then register and sign in. Use the settings below to add the demo model from **Settings → Models**. Test the connection and set the model as the default.

| Model setting | Demo value |
| --- | --- |
| Provider type | OpenAI-compatible |
| Base URL | `http://demo-model:18990/v1` |
| API key | `vector-demo-model` |
| Model ID | `vector-demo-chat` |

The demo runs on synthetic data and a scripted model, so you can exercise the application without a paid model account. Configure your own model to judge answer quality on real inputs.

## Walk through one order

1. **Start with the policy.** Open **Data Assets**, create a knowledge base, and upload the [sample approval policy](examples/fixtures/order-policy.md). Wait for the document to publish. Attach the knowledge base and ask “What does the approval policy say about SO-1042?” Open the citation to check the policy.
2. **Check the order itself.** Follow the [sample database setup](examples/README.en.md#connect-the-example-database), then ask “Look up SO-1042 in the database and find the approval policy.” The sample order is for USD 1,200 and is awaiting approval. The written policy requires finance approval for orders above USD 1,000. Check the query result and the policy citation separately.
3. **Trace the answer.** Open **Evaluation Hub** and find the corresponding trace. Use the individual spans to see what Vector retrieved, which tools ran, and where the turn spent its time. To run a full regression, add the question and expected answer to a dataset in Evaluation Hub and follow the [regression walkthrough](examples/README.en.md#run-a-regression-through-vector).

The [full demo](examples/README.en.md) also covers account recovery, the read-only SAP MCP fixture, and the evaluation assistant.

## How a request moves through Vector RAG

```mermaid
flowchart LR
    Browser["Browser"] --> Web["Web gateway"]
    Web --> API["Vector API"]
    API --> Agent["Agent"]
    Agent --> Retrieval["Knowledge retrieval"]
    Agent --> Tools["Read-only SQL and MCP"]
    Upload["Documents and database sync"] --> Jobs["PostgreSQL job queue"]
    Jobs --> Worker["Worker"]
    Worker --> Index["Qdrant index"]
    Retrieval --> Index
    Retrieval --> Visibility["PostgreSQL version and access checks"]
    Agent --> Traces["Run traces"]
    API --> Jobs
    Worker --> Experiments["Regression experiments"]
```

**Data workspace.** The worker prepares a document version before making it searchable. Qdrant finds candidate matches and PostgreSQL checks that each result belongs to the active published version the user can access. External database queries run through a read-only SQL gateway.

**Agent.** A turn can combine retrieved passages, SQL results, and enabled MCP tools. Skills guide how the Agent uses those capabilities. The main chat and the evaluation assistant select from the same per-account model catalog.

**Evaluation.** Vector pins a dataset version, queues the run, executes its own Agent through the worker, and records per-example results and scores. Deployments can also export selected run metrics to a configured external destination.

## Where to go next

| Goal | Start here |
| --- | --- |
| Set up a real deployment or run from source | [Installation and environment](docs/environment.en.md) |
| Configure a model, attach data, or inspect a run | [User guide](docs/user-guide.en.md) |
| Follow the implementation and API routes | [Architecture](backend/docs/ARCHITECTURE.en.md) |
| Check health, back up data, or publish a release | [Maintenance and release](docs/maintenance.en.md) |
| Run unit, integration, system, or delivery checks | [Test catalog](tests/README.en.md) |
| See what shipped and what still needs external credentials | [Release notes](docs/release-notes.en.md) |

The [frontend](frontend/) contains the web app and gateway. The [backend](backend/) contains the Vector API, worker, data processing, retrieval, Agent, and evaluation. The [examples](examples/) directory contains the demo setup and sample data. The [tests](tests/) directory explains how to run the checks.

[Contributing](CONTRIBUTING.en.md) · [Code of conduct](CODE_OF_CONDUCT.en.md) · [Security](SECURITY.en.md) · [Support](SUPPORT.en.md) · [Changelog](CHANGELOG.en.md)

Vector RAG code uses the [MIT License](LICENSE). See the [third-party notices](docs/third-party.en.md) for component and font licenses.
