# Using Vector RAG

[简体中文](user-guide.md) · **English**
If you have just cloned the project, start with [the order walkthrough](../README.en.md). Use this guide when you want to connect your own data or understand a result.

## Set up the account and model

Register a local account if registration is enabled. In **Settings → Models**, add the provider, endpoint, credential, and model ID. Test the connection, then set a default or select a model in the composer. The evaluation assistant uses the same account model catalog. You can pick a different model there without changing the model for the current chat.

In **Settings → Account → Security**, set up an authenticator or choose three recovery questions and save your answers. If you forget your password, use the method you configured. When using recovery questions, answer two of your three saved questions. Vector opens the new-password page after verifying your identity.

## Give the Agent access to the right source

Create a **knowledge base** when the answer depends on a policy, guide, or other document. Upload the file in **Data Assets** and wait for publication. Attach the knowledge base in chat so the Agent can search it. Open the citation and read the surrounding text to confirm that the cited passage supports the answer. If a new upload is missing from search, check its version status and processing job.

Add a **database connection** when the question depends on live records. Use a read-only account, test the connection, then select the tables you want to expose. An online SQL query reads the source table. A sync turns selected rows into searchable assets, which refresh when the sync runs. Check the SQL result for the record's current state and use retrieved documents to verify the applicable rule.

Select a **Skill** when the Agent should follow a defined procedure. Select an **MCP server** when you need a tool from another service. For example, the demo SAP tool can look up an order by ID. Review which tool and operation the Agent requests if your permission mode asks for approval. The [guided demo](../examples/README.en.md) shows how to try these paths with disposable data.

## Investigate an answer and rerun it

Open **Evaluation Hub** and locate the turn in Traces. Use the retrieval spans to check what evidence reached the model. Look at tool spans to see whether a query or external call succeeded. Use the generation span to see where the model spent its time. The evaluation assistant can help you inspect the current evaluation project after you select a model.

When you want to check whether a fix holds, save the question and expected answer in a dataset in Evaluation Hub. Follow the [Vector regression walkthrough](../examples/README.en.md#run-a-regression-through-vector) to run the same dataset version through the Agent. Compare per-example outputs and citation scores. A trace explains a particular turn, while a versioned dataset lets you repeat the check after a change.

An administrator with permission to manage the external connection can save and verify a connection in the dashboard. Use the region that issued the project keys. After the operator enables the [metrics relay](environment.en.md#enable-external-metrics-export), new runs can send timing, status, and counts to a configured external destination. Open Evaluation Hub for the full trace, including the question and answer.
