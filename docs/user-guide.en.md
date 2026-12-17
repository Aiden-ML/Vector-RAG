# User Guide

[简体中文](user-guide.md) · **English**

On a fresh checkout, start with the [order walkthrough](../README.en.md#walk-through-one-order). Use this guide when connecting your own data sources, configuring permissions, or diagnosing answer quality.

## Set up your account and models

- **Chat models**　Open Settings → Models → LLM. Choose a provider or compatible endpoint, enter credentials, discover models and test the selection. The main chat picker changes the account default. The evaluation assistant shares the catalog and saves its selection separately.
- **Reranking**　Test and save an account endpoint under Reranker. Reset restores server settings. Verify deployment, permission to send passages, pricing and latency.
- **Account recovery.** Under **Settings → Account → Security**, configure either an authenticator app (TOTP) or three recovery questions. Password recovery verifies your configured method first (requiring two correct answers out of three for recovery questions) before opening the password-reset form.
- **Chat history**　Use + to open another tab in the project. The sidebar menu pins, renames, archives or deletes a session. Restore it from the archived filter. Closing a tab keeps the record.

## Connect data sources and tools

- **Documents**　Upload under Assets and attach the collection after publication. Check the final answer after verification, as drafts can change. Original links below the answer match document, version and chunk, with one link per version. Missing, deleted, unpublished or inaccessible originals cannot be opened.
- **Live business records vs. indexed rows (Database connections).** Register a read-only database account, test connectivity, and allowlist the tables to expose:
  - **Online SQL**　Check the time window, filters and aggregation against the source at query time. `[sql:Q1]` refers to query evidence. Grant the database role read access only to the required views or tables.
  - **Incremental sync** imports selected rows into searchable vector assets that refresh whenever a sync job runs.
- **Procedures and external integrations (Skills and MCP).** Enable a **Skill** (or invoke `/skill`) when the Agent should follow a structured workflow, and enable an **MCP server** (such as `/mcp:sap-demo` in the demo) to call external service tools. Whenever the active permission mode requires confirmation, inspect the requested tool name and arguments before approving execution. Try each capability with disposable fixtures in the [guided demo](../examples/README.en.md).

## Diagnose a turn and run regressions

1. Under Tracing, find the request by project and time. Inspect recorded steps and errors. Dashboards can hide empty panels. Missing cost does not imply free usage. Click the assistant button to toggle the panel.
2. Review Phoenix samples and runs in Datasets & Experiments and check bindings and scores in Evaluators. For Worker regression, [create a Vector snapshot separately](../examples/README.en.md#run-a-regression-through-vector).

Administrators can configure Langfuse in settings. Check [relay and Phoenix access](environment.en.md) separately.
