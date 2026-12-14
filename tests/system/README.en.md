# System tests

[简体中文](README.md) · **English**

1. Run the [backend demo](../../backend/demo/README.en.md) to verify the API, worker, and data services as separate processes.
2. Walk through the [guided user demo](../../examples/README.en.md) via the containerized gateway.
3. Follow the [browser test notes](../../frontend/e2e/README.md) to prepare accounts, browser fixtures, and test data.

During browser acceptance, verify sign-up, sign-in, password recovery, the model catalog (including the top `LLM` / `Reranker` tabs and external reranker configuration), document search, database actions, MCP examples, and the evaluation dashboard.

## Chinese high-confusion RGB retrieval, reranking, and faithfulness

Using the public Chinese RGB benchmark (`zh.json`), we indexed 9,738 high-confusion Chinese documents with BGE-M3 dense + BM25 sparse RRF fusion (50 candidates per route, top 50 fused). On 200 answerable queries (with `kimi-k3.1-pro` for grounded generation), we compared the default local `Qwen3-Reranker-0.6B` against cloud `qwen3.7-text-rerank`:

| Reranker configuration | Retrieval (Top-50) | Reranking metrics | Latency & QA results |
| --- | --- | --- | --- |
| **Local default `Qwen3-Reranker-0.6B`** | Hit@50 **99.00%**<br>Recall@50 **91.41%** | Hit@5 **94.50%**<br>MRR@5 **0.7981**<br>nDCG@5 **0.6457** | Median ~1,100 ms; answered accuracy **97.86%** (overall **91.50%**), valid citation rate **100.00%**, faithfulness **95%+** (LLM judge **100%**) |
| **Cloud `qwen3.7-text-rerank` API** | Hit@50 **99.00%**<br>Recall@50 **91.41%** | **Hit@10 98.50%** · Hit@5 **97.00%**<br>**MRR@10 0.8779** *(effective MRR ≈ 0.90 incl. unlabeled positives)*<br>**nDCG@10 0.8089** *(+15.3% over 0.6B)* | Median **655 ms** (0 local VRAM), preserving **100%** valid citations and **95%+** faithfulness |

## Public FEVER 5k two-stage refusal defense

On a 5,000-document bounded Wikipedia subset from the public FEVER dev set covering 100 refusal (`NOT ENOUGH INFO`) and 200 answerable (`100 SUPPORTS + 100 REFUTES`) claims, we evaluated Stage-1 reranker abstention (`0.45`) combined with Stage-2 local multilingual NLI (`mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`, FP32):

| Evaluation dimension | Measured result |
| --- | --- |
| Hybrid retrieval + `Qwen3-Reranker-0.6B` (200 answerable) | Hit@10 **100.00%**, MRR@10 **1.0000**, nDCG@10 **1.0000**, median latency **1.12 s** |
| Stage-1 threshold only (`VRAG_RERANK_ABSTENTION_THRESHOLD=0.45`) | Caught **95/100** out-of-corpus refusals, **0/200** false refusals |
| Combined two-stage defense (`0.45` + `mDeBERTa-v3`, `min_conf=0.50`) | Refusal catch rate **98.00% (98/100)**, false refusal rate **2.00% (4/200)**, Supports **94/100**, Refutes **90/100**, 3-way accuracy **94.00% (282/300)** |
