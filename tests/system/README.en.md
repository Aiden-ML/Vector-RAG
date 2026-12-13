# System tests

[简体中文](README.md) · **English**

1. Run the [backend demo](../../backend/demo/README.en.md) to exercise API, worker, and data services as separate processes.
2. Run the [user walkthrough](../../examples/README.en.md) against the packaged web gateway.
3. Consult the [browser test harness](../../frontend/e2e/README.md) for its account, browser, and fixture prerequisites.

For browser acceptance, check registration, login, password recovery, the model list, document retrieval, database operations, the MCP fixture, and the evaluation workspace.

## SciFact retrieval and claim verification

### Full run on 300 claims

On December 14, 2026 we used 5,183 abstracts from the SciFact corpus. Each parent and child contained the same title and abstract. We reused document embeddings and rebuilt the index. This run exercises retrieval through verdict generation in stages. It does not benchmark parsing, long-document splitting, open-ended answers or production latency.

| Stage | Result |
| --- | --- |
| BGE-M3 dense + BM25, RRF, 50 per route | Recall@50 93.20%. All 15,000 candidates passed visibility checks |
| Qwen3-Reranker-0.6B Q4_K_M | Recall@10 90.13%, Hit@10 90.67%, MRR@10 0.7420, nDCG@10 0.7750 |
| Local verifier, 3,000 claim-document pairs | 293/300 correct, macro F1 0.9752 |
| DeepSeek V4 Pro confirmation | 283/300 correct, macro F1 0.9471 |
| Citation and verdict both correct | 171/179 published decisions |
| Statement faithfulness | 65.74% across all 179 non-abstentions |

Graph retrieval and rewriting were off. We saved ranks and replayed the same text through a GPU export of the verifier. The answer service consumed its scores. It withheld 111 claims locally and sent only selected quotes and the preliminary verdict for 189 claims to `deepseek-v4-pro`. The model declined ten correct support decisions. Final recall by class was 112/124 support, 63/64 contradiction and 108/112 insufficient. The model used 66,240 tokens for confirmation, excluding judging and the connection probe.

Retrieval uses BEIR relevance labels. Verification uses SciFact development labels and evidence IDs. A relevant article can lack decisive evidence. This is a development benchmark used during tuning. For faithfulness, we restated each non-abstention as the claim or its negation. The same model judged those statements against the selected quotes using the statement evaluator. Negation and missing context can affect this automated score. The production output contains a verdict and citation, without free-form explanation.

Run `python tests/system/scifact/pipeline_score.py` to recompute the metrics from [per-query results](scifact/pipeline.csv). The confusion matrices list support, contradiction and insufficient evidence in that order, with gold labels on rows.

### Why contradiction scores vary

For the 66 published contradictions, statement faithfulness averaged 50.76% on the first pass. [A separate diagnostic pass](scifact/contradiction_audit.csv) scored the same quotes at 54.17% and full abstracts at 64.02%. On 15 items the evaluator extracted only the original claim, dropping the negation. All 15 scored zero. Full abstracts also moved 12 scores from one to zero. These results combine evidence scope and judge variability.

When asked to classify the original claim against just the quotes without seeing the pipeline verdict, the same model returned 52 contradictions, nine insufficient and five support decisions. This measures agreement. Use gold verdicts and citations to assess this task. Keep statement faithfulness separate for free-form answers.

### Earlier comparison on 60 claims


The December 14, 2026 evaluation used two samples. We recomputed retrieval metrics from [saved rankings](scifact/retrieval.csv) for 300 queries. We then fixed the top ten documents for 60 queries, scored all 600 claim-document pairs again and called the answer model when required.

### Retrieval

On the SciFact development set, reciprocal rank fusion retained 50 candidates from BGE-M3 dense retrieval and BM25. Graph retrieval was off. Both rerankers received the same candidates, original query, titles and complete abstracts.

| Reranker | Recall@10 | Hit@10 | MRR@10 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: |
| BGE-Reranker-v2-m3 Q8 | 84.84% | 86.00% | 0.7001 | 0.7299 |
| Qwen3-Reranker-0.6B Q4_K_M | 90.13% | 90.67% | 0.7420 | 0.7749 |

For 272 queries, the top ten contained at least one relevant document. Recall averages the fraction of relevant documents retrieved per query. Mean reciprocal rank measures the position of the first relevant document. Normalized discounted cumulative gain measures the ranking of all relevant documents.

### Claim verification

We sampled 20 claims per class in this order — support, contradiction, insufficient evidence. We sorted IDs as strings within each class and sampled sequentially with Python 3.12 and `random.Random(20261214)`. All 40 answerable claims had an annotated document in the top ten.

| Stage | Support | Contradiction | Insufficient evidence | Accuracy |
| --- | ---: | ---: | ---: | ---: |
| Previous generation and review | 18/20 | 17/20 | 12/20 | 47/60 · 78.33% |
| Local verifier alone | 20/20 | 19/20 | 19/20 | 58/60 · 96.67% |
| After answer model confirmation | 18/20 | 19/20 | 19/20 | 56/60 · 93.33% |

We used the current sentence splitter and [scientific verification weights](../../docs/third-party.en.md). A local GPU computed document and sentence scores in batches before `verify_claim` processed them. DeepSeek V4 Pro used temperature zero with thinking disabled. The verifier skipped generation for 20 claims, including 19 correct abstentions. Disagreement blocked two more answers. For 37 of the 40 answerable claims, the final verdict was correct and cited an annotated document.

Compared with the previous run on the same claims and rankings, external calls fell from 142 to 40. Combined input and output tokens fell from 549,221 to 14,645. Counts exclude connection probes, local inference and retrieval. Token savings do not measure total system cost.

We reused this development sample during tuning. The checkpoint targets this task. An earlier run preserved dataset sentence boundaries and classified 59 of 60 claims correctly before confirmation. This report uses the latest run with automatic sentence splitting. The results cover English classification with fixed rankings. They do not measure free-form answers, Chinese business questions or end-to-end latency.

### Recompute the metrics

Run `python tests/system/scifact/score.py` from the repository root. It reads the rankings and [per-claim records](scifact/verification.csv) using only the Python standard library. Join the files by ID. The `baseline` fields contain the previous ranking and previous verdict, respectively. The `verifier` and `final` columns separate independent predictions from published decisions.
