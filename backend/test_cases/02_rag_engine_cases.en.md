# RAG engine test cases

English · [简体中文](02_rag_engine_cases.md)

| Case | Priority | Scenario | Procedure | Expected result | Automated coverage |
| --- | --- | --- | --- | --- | --- |
| `TC-RAG-001` | P0 | Partial provider settings | Initialize settings with incomplete LLM or reranker credentials. | Configuration validation fails at startup. | `test_rag.py::test_rag_config_rejects_partial_llm_or_rerank_settings` |
| `TC-RAG-002` | P0 | Citation verification | Supply valid, fabricated, and missing citations for the same evidence. | Valid references pass. Invalid or absent references produce a partial result. | `test_rag.py::test_citation_verifier_and_prompt_builder` |
| `TC-RAG-003` | P1 | Capability endpoint | Query RAG capabilities on an initialized platform. | The response reports modes, pipeline nodes, and provider availability with credentials omitted. | `test_rag.py::test_rag_capabilities_and_search_modes_with_parent_hydration` |
| `TC-RAG-004` | P0 | Retrieval modes and parents | Search published Markdown and code in hybrid, dense, and sparse modes. | Results provide references, parent content, locators, and timings. | `test_rag.py::test_rag_capabilities_and_search_modes_with_parent_hydration` |
| `TC-RAG-005` | P1 | Metadata filters | Search across file and code sources with the code-only filter. | Results are restricted to code. | `test_rag.py::test_rag_capabilities_and_search_modes_with_parent_hydration` |
| `TC-RAG-006` | P0 | Database visibility | Search immediately after version replacement or soft deletion while stale vectors are present. | PostgreSQL visibility excludes deleted and inactive matches. | `test_rag.py::test_rag_user_isolation_version_switch_and_tombstone_double_check` |
| `TC-RAG-007` | P0 | User isolation | Search from an account that does not own the matching document. | The evidence list is empty. | `test_rag.py::test_rag_user_isolation_version_switch_and_tombstone_double_check` |
| `TC-RAG-008` | P0 | Rerank fallback | Compare working and HTTP 503 rerank providers with reranking enabled. | Successful reranking changes order. Failure retains RRF and emits a warning. | `test_rag.py::test_rag_rerank_and_graceful_fallback` |
| `TC-RAG-009` | P0 | Rewrite and grounded answer | Request a rewrite with configured LLM and matching material. | A successful response returns the rewritten query and verified citations. | `test_rag.py::test_rag_rewrite_grounded_answer_citations_and_sse_stream` |
| `TC-RAG-010` | P0 | No visible evidence | Ask about a topic with no visible matches. | Returns `insufficient_evidence` before invoking the LLM. | `test_rag.py::test_rag_rewrite_grounded_answer_citations_and_sse_stream` |
| `TC-RAG-011` | P0 | SSE ordering | Use the streaming answer endpoint with a streaming model. | Events arrive as evidence, deltas, then final results with verified citations. | `test_rag.py::test_rag_rewrite_grounded_answer_citations_and_sse_stream` |
| `TC-RAG-012` | P1 | Unconfigured generation | Call the answer endpoint without an LLM. | Generation returns HTTP 503 while search remains available. | `test_rag.py::test_rag_unconfigured_llm_fails_closed` |
