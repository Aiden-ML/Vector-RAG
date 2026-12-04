# Vector RAG user guide

English · [简体中文](user-guide.zh-CN.md)

## Sign in and configure a model

Register a local account if registration is enabled. After sign-in, open **Settings → Models** to add a provider, model, endpoint, and credential. Select a default. The chat and evaluation assistant use the same configured model list.

Open **Settings → Account → Security** to set up an authenticator and recovery questions. If you forget the password, complete identity verification first. Enter and confirm the new password on the next page.

## Use project data

Open **Data Workspace** to create a knowledge base or database connection. Upload a document and wait for processing. For a database connection, use a read-only account, test the connection, and select the tables to use. In a conversation, use the source picker to attach the intended sources. Check the citations and tool receipts to see which evidence supported the answer.

## Use tools and the evaluation workspace

Use the tool picker to select a skill or Model Context Protocol (MCP) server. Use permissions to control tool execution. Check the requested operation before approving it.

Open the **Evaluation Dashboard** to review traces, datasets, experiments, and evaluators. Use the evaluation assistant to draft an analysis scoped to the current Phoenix project. Select a configured model before sending.

An administrator with Langfuse configuration access can save and verify an external connection in the dashboard. Select the
region that issued the project keys. A successful connection test confirms
access to the Langfuse project. When the operator enables the
[Langfuse relay](environment.md#enable-optional-langfuse-export), new runs
send timing, status, and counts to Langfuse. Open Phoenix to inspect
the full traces, including the query and answer.
