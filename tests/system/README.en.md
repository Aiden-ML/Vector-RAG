# System tests

[简体中文](README.md) · **English**

1. Run the [backend demo](../../backend/demo/README.en.md) to verify the API, worker, and data services as separate processes.
2. Walk through the [guided user demo](../../examples/README.en.md) via the containerized gateway.
3. Follow the [browser test notes](../../frontend/e2e/README.md) to prepare accounts, browser fixtures, and test data.

During browser acceptance, verify sign-up, sign-in, password recovery, the model catalog (including the top `LLM` / `Reranker` tabs and external reranker configuration), document search, database actions, MCP examples, and the evaluation dashboard.

## Decide what would justify a change

Fix the questions, data version and expected results before changing one variable. Track failures separately for each task.

| Task | Check | Counterexamples |
| --- | --- | --- |
| Documents | Verify the version, passage and conclusion. | Superseded policies, exact thresholds and absent evidence. |
| Database | Compare results and aggregates with reference SQL on the same snapshot. | Month boundaries, duplicate joins, nulls and unauthorized tables. |
| Optional cross-source questions | Verify each source separately and check the inference. | A current policy may not apply to a historical order. |

## Two historical comparisons and their limits

Counts come from the [previous system notes](https://github.com/Aiden-ML/Vector-RAG/blob/fcb475a4d0526e06c1f9d656b2dfed63b012ca9a/tests/system/README.md). These runs were not repeated here. The table did not ship with complete per-question results, invoices or reproducible corpus snapshots. It cannot certify this build.

**Cloud reranking.** On 200 Chinese RGB questions, BGE-M3 and BM25 produced a fused pool capped at 50. Local `Qwen3-Reranker-0.6B` and hosted `qwen3.7-text-rerank` had 189 and 194 top-five hits respectively. A net gain of five says nothing about individual regressions or additional correct answers. Compare rankings at the same cutoff.

The cost difference is unknown. For the same workload and period, record billed units, retries, networking and allocated local compute. Divide the difference in total costs by the net gain in correct answers only when that gain is positive. Otherwise report costs and failures separately. Check whether queries and candidate text may leave the deployment.

**Abstention.** In the bounded FEVER sample, a rerank threshold of 0.45 let through 5 of 100 insufficient-evidence questions and rejected 0 of 200 answerable ones. Adding a local three-way verifier changed these counts to 2 and 4. With equal penalties, binary decision errors rose from 5 to 6. On this mix, preventing three misses would have to outweigh four extra false refusals and the additional inference cost. Re-estimate prevalence and costs for the target domain and validate on held-out cases.

Neither comparison measures SQL correctness, cross-source reasoning, production capacity or user satisfaction.

## Local concurrency check

One account cycled through four queries over six TLC files and 29 chunks. After warmup, 40 serial calls and ten batches of four concurrent calls each returned nonempty evidence on all requests. This internal search used stub embeddings, hybrid retrieval, 20 candidates, up to five results and parent context. Rewriting, graph search, reranking and tracing were off. It bypassed the browser, gateway, SQL and answer generation. Relevance and end-to-end capacity remain unmeasured.
