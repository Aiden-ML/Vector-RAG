# Evaluation and telemetry test cases

English · [简体中文](04_eval_telemetry_cases.md)

| Case | Priority | Scenario | Procedure | Expected result | Automated coverage |
| --- | --- | --- | --- | --- | --- |
| `TC-EVAL-001` | P0 | Trace persistence | Query published documents through RAG and Agent, including streaming routes, then open trace details. | Five route types are recorded with child spans for retrieval, visibility, generation, and citations. | `test_evaluation_platform.py::test_eval_capabilities_full_link_traces_and_phoenix_otlp` |
| `TC-EVAL-002` | P0 | Telemetry summary | Request a summary after several traces exist. | Counts, success, p50/p95 latency, tokens, citation accuracy and route distributions match stored runs. | `test_evaluation_platform.py::test_eval_capabilities_full_link_traces_and_phoenix_otlp` |
| `TC-EVAL-003` | P0 | Phoenix OTLP export | Set the collector endpoint, run workflows and flush telemetry. | The receiver receives an OTLP batch with OpenInference span kinds. | `test_evaluation_platform.py::test_eval_capabilities_full_link_traces_and_phoenix_otlp` |
| `TC-EVAL-004` | P0 | Live SSE updates | Subscribe to telemetry and issue an owned search in parallel. | A trace event arrives without polling and stays scoped to the current account. | `test_evaluation_platform.py::test_realtime_telemetry_sse_stream_pushes_live_traces` |
| `TC-EVAL-005` | P0 | Synchronous judge metrics | Run a batch against published documents with the judge enabled. | The four semantic metrics, pass rate, trace IDs and gate results are returned. | `test_evaluation_platform.py::test_ragas_sync_and_async_evaluation_runs_with_llm_judge` |
| `TC-EVAL-006` | P0 | Async evaluation queue | Submit an asynchronous run and poll while a Worker is active. | The server initially returns HTTP 202 with pending state. The completed job becomes succeeded. | `test_evaluation_platform.py::test_ragas_sync_and_async_evaluation_runs_with_llm_judge` |
| `TC-EVAL-007` | P0 | Ranking metrics | Evaluate first-rank hits, lower-rank hits and misses. | Recall@K, MRR and NDCG@K agree with their definitions. | `test_evaluation_platform.py::test_metrics_math_ir_generation_and_safety` |
| `TC-EVAL-008` | P0 | Generation metrics | Score Chinese and English answers containing inline citations. | The scorer strips citations and computes exact match, token F1 and ROUGE-L. | `test_evaluation_platform.py::test_metrics_math_ir_generation_and_safety` |
| `TC-EVAL-009` | P0 | Expected refusals | Run an evidence-free question marked as requiring refusal. | A valid refusal with no invented citation passes and gives a refusal rate of one. | `test_evaluation_platform.py::test_trustrag_ir_refusal_adversarial_and_ab_compare` |
| `TC-EVAL-010` | P0 | Adversarial metrics | Evaluate the defensive fixtures against forbidden content and citations. | Correctly defended samples record zero attack success and full defense. | `test_evaluation_platform.py::test_trustrag_ir_refusal_adversarial_and_ab_compare` |
| `TC-EVAL-011` | P0 | Compare runs | Compare two completed runs using the A/B endpoint. | The comparison shows deltas and improvements, treating reduced latency and attack success as gains. | `test_evaluation_platform.py::test_trustrag_ir_refusal_adversarial_and_ab_compare` |
| `TC-EVAL-012` | P0 | Version release gate | Evaluate passing version one and failing version two. | Version one is published. Version two is cleaned up and never displaces it. | `test_evaluation_platform.py::test_version_release_gate_publishes_pass_and_rejects_fail` |
