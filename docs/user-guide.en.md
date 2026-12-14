# User Guide

[简体中文](user-guide.md) · **English**

On a fresh checkout, start with the [order walkthrough](../README.en.md#walk-through-one-order). Use this guide when connecting your own data sources, configuring permissions, or diagnosing answer quality.

## Set up your account and models

- **Chat models (LLM).** Open **Settings → Models** (defaulting to the **LLM** tab at the top). Built-in providers only need an API key to discover available models; custom OpenAI-compatible endpoints are also supported. Test the connection, then set a default model or switch models per conversation in the composer. The evaluation assistant shares the same account model catalog without altering your active chat selection.
- **External rerankers (Reranker).** Switch to the **Reranker** tab at the top of **Settings → Models**. The server defaults to the lightweight local `Qwen3-Reranker-0.6B`, which runs comfortably on standard hardware. To connect a larger cloud reranker, choose **External Reranker API**: built-in providers (Alibaba Cloud DashScope and SiliconFlow) prefill the endpoint and protocol so you only enter an API key, auto-discover available rerank models (or type a custom model ID), run a connectivity check, and save. Choose **Custom Compatible Endpoint** when specifying a self-hosted URL and protocol, and revert to the local default at any time with one click.
- **Account recovery.** Under **Settings → Account → Security**, configure either an authenticator app (TOTP) or three recovery questions. Password recovery verifies your configured method first (requiring two correct answers out of three for recovery questions) before opening the password-reset form.

## Connect data sources and tools

- **Policies, guides, and code (Knowledge bases).** Create a knowledge base in **Data Assets** and upload files. Once the background worker publishes the version (`published`), attach the knowledge base in chat (or mention it with `@kb`). Click inline citations to inspect the matched passage in context. If a newly uploaded file does not appear in search results, check its version status and background job in Data Assets.
- **Live business records vs. indexed rows (Database connections).** Register a read-only database account, test connectivity, and allowlist the tables to expose:
  - **Online read-only SQL** queries the live source table directly—use this for current record states, balances, or aggregations.
  - **Incremental sync** imports selected rows into searchable vector assets that refresh whenever a sync job runs.
- **Procedures and external integrations (Skills and MCP).** Enable a **Skill** (or invoke `/skill`) when the Agent should follow a structured workflow, and enable an **MCP server** (such as `/mcp:sap-demo` in the demo) to call external service tools. Whenever the active permission mode requires confirmation, inspect the requested tool name and arguments before approving execution. Try each capability with disposable fixtures in the [guided demo](../examples/README.en.md).

## Diagnose a turn and run regressions

1. **Inspect a single trace.** Open **Evaluation Hub → Traces** and select the turn. Check retrieval spans to verify what evidence reached the model, tool spans to confirm SQL or MCP outputs, and generation spans to identify latency bottlenecks. After choosing a model, you can also ask the evaluation assistant to analyze traces in the active project.
2. **Replay a versioned dataset.** Traces explain one turn; versioned datasets verify that changes hold across edge cases. Save representative prompts and expected answers to a dataset in Evaluation Hub, then follow the [regression guide](../examples/README.en.md#run-a-regression-through-vector) to replay the pinned dataset version through the Agent and compare per-example outputs and citation scores.

Administrators permitted to manage external connections can save and test monitoring credentials in the dashboard (matching the region that issued the project keys). Once an operator enables the [external metrics relay](environment.en.md#enable-external-metrics-export), new runs export latency, status, and count metrics externally while keeping full prompt-and-answer traces inside Evaluation Hub.
