# Vector RAG user guide

## Sign in and configure a model

Register a local account if registration is enabled. After sign-in, open **Settings → Models** to add a provider, model, endpoint, and credential. Select a default. The chat and evaluation assistant use the same configured model list.

Open **Settings → Account → Security** to set up an authenticator and recovery questions. If you forget the password, complete identity verification first. Enter and confirm the new password on the next page.

## Use project data

Open **Data Workspace** to create a knowledge base or database connection. Upload a document and wait for processing. For a database connection, use a read-only account, test the connection, and select the tables to use. In a conversation, use the source picker to attach the intended sources. Check the citations and tool receipts to see which evidence supported the answer.

## Use tools and the evaluation workspace

Use the tool picker to select a skill or Model Context Protocol (MCP) server. Use permissions to control tool execution. Check the requested operation before approving it.

Open the **Evaluation Dashboard** to review traces, datasets, experiments, and evaluators. Use the evaluation assistant to draft an analysis scoped to the current Phoenix project. Select a configured model before sending. Langfuse is an optional external integration in the dashboard. Enter the credentials for the matching Langfuse region through the application settings.
