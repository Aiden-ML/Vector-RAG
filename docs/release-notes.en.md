# Vector RAG 0.1.0 Pre-release Notes

[简体中文](release-notes.md) · **English**

This build delivers the self-hosted Vector RAG workspace, including local authentication with two-step account recovery, a shared per-account model catalog, document and database ingestion, the stateful Agent runtime, and an integrated tracing and regression evaluation hub.

- **Packaged quick start:** Follow [Run the local demo](../README.en.md#run-the-local-demo) to launch the Compose stack.
- **Scenario walkthroughs:** Use the [guided demo](../examples/README.en.md) to exercise the approval knowledge base, read-only order database, synthetic SAP MCP server, and order-review skill.
- **Verification suites:** Use the [test catalog](../tests/README.en.md) to run unit, integration, system, and Compose acceptance checks.

The bundled demo runs on synthetic records and a deterministic model service. Connecting live LLM providers, production SAP environments, or external monitoring collectors requires your own service credentials. Source installations and Compose deployments each provide dedicated verification paths.

## Working tree validation

[Unreleased changes](../CHANGELOG.en.md) address local observations including stale model errors, missing project history and generic verification errors despite tool results. Switch projects and reload, then check the saved final answer, source version and actual tool calls.

A separate local walkthrough used NYC TLC fare documents and January 2025 yellow taxi trips. The document case checked congestion charges against the original. Filtering by local pickup month and `payment_type=2` returned 390,423 trips in that snapshot. The database and prepared documents are not bundled. Customer interviews, production traffic and a labeled business suite are unavailable. Earlier Compose acceptance predates these changes.
