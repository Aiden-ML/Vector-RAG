# 02 · Vector RAG 引擎测试用例（Haystack + Qdrant）

[English](02_rag_engine_cases.en.md) · 简体中文

覆盖模块：`rag/config`、`rag/pipeline`、`rag/components`、`rag/prompts`、`api_rag`。

| 用例编号 | 测试场景 | 优先级 | 前置条件 | 核心测试步骤 | 预期结果 | 自动化映射 |
| --- | --- | --- | --- | --- | --- | --- |
| `TC-RAG-001` | 半残缺 LLM / Rerank 配置启动期 Fail-Closed 校验 | P0 | 仅配置 `base_url` 缺 `api_key` 或 `model` | 构造 `Settings` | 立即抛出配置校验错误，禁止半残缺状态带病上线 | `test_rag.py::test_rag_config_rejects_partial_llm_or_rerank_settings` |
| `TC-RAG-002` | 引用核验器与 Prompt 构建器单元测试 | P0 | 召回 2 条证据 `E1`/`E2` | 测试合法 `[ref:E1]`、编造 `[ref:E99]`、缺失引用三种回答 | 合法回答保持 `succeeded`；编造/缺失引用自动降级 `partial` 并列出 `invalid_citations` | `test_rag.py::test_citation_verifier_and_prompt_builder` |
| `TC-RAG-003` | RAG 能力探针接口（脱敏不泄露密钥） | P1 | 已初始化 Platform | 调用 `GET /v1/rag/capabilities` | 返回引擎版本、支持模式、Haystack 节点、模型开关，不含任何 API Key | `test_rag.py::test_rag_capabilities_and_search_modes_with_parent_hydration` |
| `TC-RAG-004` | Hybrid (RRF) / Dense / Sparse 三种检索模式与父块回填 | P0 | 已发布 Markdown 与代码文档 | 分别以 `hybrid`/`dense`/`sparse` 调用 `POST /v1/rag/search` | 返回带 `ref_id`、完整父块正文 `parent_content`、精确 `locator` 与 `trace` 耗时 | `test_rag.py::test_rag_capabilities_and_search_modes_with_parent_hydration` |
| `TC-RAG-005` | 元数据过滤（`source_ids`/`source_types`/`doc_ids`） | P1 | 用户拥有 `file` 与 `code` 两类文档 | 检索时指定 `filters.source_types=["code"]` | 结果严格限定在 `code` 源文档，不混入 Markdown 文档 | `test_rag.py::test_rag_capabilities_and_search_modes_with_parent_hydration` |
| `TC-RAG-006` | PG 可见性二次核验防软删除/切换脏读 | P0 | 文档刚完成 v1→v2 切换或软删除 | 立即触发 `POST /v1/rag/search` | 即使 Qdrant 存在在途旧版本点，PG `visible_chunk_ids` 核验后绝不返回已删或非活动版本 | `test_rag.py::test_rag_user_isolation_version_switch_and_tombstone_double_check` |
| `TC-RAG-007` | 跨用户检索隔离 | P0 | Alice 已发布文档，Bob 无文档 | Bob 发起同关键词 `POST /v1/rag/search` | Bob 返回空 `evidences=[]`，绝不越权命中 Alice 向量 | `test_rag.py::test_rag_user_isolation_version_switch_and_tombstone_double_check` |
| `TC-RAG-008` | 外部 Rerank 精排与故障安全回退 | P0 | 分别在 Rerank 正常与返回 503 时检索 | 开启 `use_rerank=true` 调用 `POST /v1/rag/search` | 正常时按精排分数重排；故障时安全回退 RRF 排序并附带 `warnings` 不抛 500 | `test_rag.py::test_rag_rerank_and_graceful_fallback` |
| `TC-RAG-009` | Query 改写与接地问答严格引用 | P0 | 已配置 LLM 且知识库有证据 | 开启 `rewrite_query=true` 调用 `POST /v1/rag/answer` | 返回改写后查询、`status=succeeded`、核验通过的 `citations` 与空 `invalid_citations` | `test_rag.py::test_rag_rewrite_grounded_answer_citations_and_sse_stream` |
| `TC-RAG-010` | 无可见证据直接拒答（不浪费 LLM Token） | P0 | 查询词在知识库无匹配证据 | 调用 `POST /v1/rag/answer` | 直接返回 `status=insufficient_evidence` 且不调用上游 LLM | `test_rag.py::test_rag_rewrite_grounded_answer_citations_and_sse_stream` |
| `TC-RAG-011` | SSE 流式问答事件序（`evidences` → `delta` → `final`） | P0 | 已配置流式 LLM | 调用 `POST /v1/rag/answer/stream` | 依次推送 `evidences`、`delta`、`final`（含核验后的完整引用结构） | `test_rag.py::test_rag_rewrite_grounded_answer_citations_and_sse_stream` |
| `TC-RAG-012` | 未配置 LLM 时问答端点 Fail-Closed | P1 | `llm_base_url` 未配置 | 调用 `POST /v1/rag/answer` | 返回明确 `503` 错误码而非崩溃，检索端点 `/search` 仍可正常服务 | `test_rag.py::test_rag_unconfigured_llm_fails_closed` |
