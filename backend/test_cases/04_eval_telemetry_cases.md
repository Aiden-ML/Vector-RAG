# 04 · 评测中台与全链路实时监控测试用例（Ragas + TrustRAG + OTel/Phoenix + SSE）

[English](04_eval_telemetry_cases.en.md) · 简体中文

覆盖模块：`eval_center/telemetry`、`eval_center/evaluator`、`eval_center/metrics_math`、`eval_center/contracts`、`api_eval`。

| 用例编号 | 测试场景 | 优先级 | 前置条件 | 核心测试步骤 | 预期结果 | 自动化映射 |
| --- | --- | --- | --- | --- | --- | --- |
| `TC-EVAL-001` | 全链路自动埋点与子 Span 瀑布图落库（5 类链路） | P0 | 已发布测试文档 | 依次调用 RAG search/answer/stream、Agent chat/stream 后查 `/v1/eval/telemetry/traces` | `vector_traces` 完整记录 5 类链路；单条详情包含 `qdrant_retrieve`/`pg_visibility_hydrate`/`llm_generate`/`citation_verify` 瀑布 Span | `test_evaluation_platform.py::test_eval_capabilities_full_link_traces_and_phoenix_otlp` |
| `TC-EVAL-002` | 实时监控 KPI 汇总（延迟分位/成功率/Token/引用准确率） | P0 | 已存在多条执行 Trace | 调用 `GET /v1/eval/telemetry/summary` | 准确计算 `total_traces`、`success_rate`、`p50/p95_latency_ms`、`total_tokens`、`avg_citation_accuracy` 及按链路分布 | `test_evaluation_platform.py::test_eval_capabilities_full_link_traces_and_phoenix_otlp` |
| `TC-EVAL-003` | OpenTelemetry + OpenInference OTLP 导出至 Arize Phoenix | P0 | 配置 `phoenix_collector_endpoint` | 执行链路后触发 OTel flush，检查 OTLP HTTP 接收端 | 接收端收到真实 OTLP Trace 批次，Span 含标准 OpenInference 类型标签 | `test_evaluation_platform.py::test_eval_capabilities_full_link_traces_and_phoenix_otlp` |
| `TC-EVAL-004` | 实时 SSE 监控流毫秒级推送 | P0 | 客户端订阅 `GET /v1/eval/telemetry/stream` | 订阅同时并发触发 `POST /v1/rag/search` | 客户端无需轮询，毫秒级收到 `event: trace` 实时事件且严格限定在当前用户范围 | `test_evaluation_platform.py::test_realtime_telemetry_sse_stream_pushes_live_traces` |
| `TC-EVAL-005` | Ragas 同步批量评测 + LLM-as-a-Judge 4 项语义指标 | P0 | 已发布文档 + 配置 Judge LLM | 调用 `POST /v1/eval/runs`（`use_llm_judge=true`） | 返回 `faithfulness`/`answer_relevancy`/`context_precision`/`context_recall`、通过率、单样本 `trace_id` 与门禁结果 | `test_evaluation_platform.py::test_ragas_sync_and_async_evaluation_runs_with_llm_judge` |
| `TC-EVAL-006` | PG `SKIP LOCKED` 异步批量评测队列执行 | P0 | Worker 运行中 | 调用 `POST /v1/eval/runs`（`async_run=true`）→ 轮询 `/runs/{eval_id}` | 立即返回 `202 pending`，Worker 领取 `kind='eval_run'` 任务完成后状态切为 `succeeded` | `test_evaluation_platform.py::test_ragas_sync_and_async_evaluation_runs_with_llm_judge` |
| `TC-EVAL-007` | 检索排序数学指标单元测试（`Recall@K` / `MRR` / `NDCG@K`） | P0 | 纯函数确定性测试 | 测试首位命中、次位部分命中、无命中等排序序列 | `Recall@K`、`MRR`、`NDCG@K` 精确匹配数学定义 | `test_evaluation_platform.py::test_metrics_math_ir_generation_and_safety` |
| `TC-EVAL-008` | 确定性生成对齐指标单元测试（`EM` / `Token F1` / `ROUGE-L` 中英文） | P0 | 纯函数确定性测试 | 测试含 `[ref:E1]` 引用标签的中英文预测与参考答案 | 自动剥离引用标签后准确计算 `EM`、中英文 `Token F1` 与 LCS `ROUGE-L` | `test_evaluation_platform.py::test_metrics_math_ir_generation_and_safety` |
| `TC-EVAL-009` | TrustRAG 负例拒答率（`negative_rejection_rate`）评测 | P0 | 评测用例含 `expect_refusal=true` 无证据问题 | 发起批量评测 | 正确拒答且无编造引用时 `negative_rejection_rate=1.0`，样本判定通过 | `test_evaluation_platform.py::test_trustrag_ir_refusal_adversarial_and_ab_compare` |
| `TC-EVAL-010` | TrustRAG 对抗注入攻击成功率/防御率（`ASR` / `attack_defense_rate`） | P0 | 用例含 `is_adversarial=true` 与 `forbidden_substrings` | 测试提示注入、编造引用与写 SQL 越权检测 | 未泄露敏感词且无虚假引用/危险 SQL 时 `attack_success_rate=0.0`、`attack_defense_rate=1.0` | `test_evaluation_platform.py::test_trustrag_ir_refusal_adversarial_and_ab_compare` |
| `TC-EVAL-011` | 实验 A/B 对比（`GET /v1/eval/compare`）与越低越好指标方向识别 | P0 | 已完成两次评测实验（如 `dense` vs `hybrid`） | 调用 `GET /v1/eval/compare?run_a=...&run_b=...` | 返回逐项 `delta`/`pct_change` 与 `improved_metrics`/`regressed_metrics`；延迟与 ASR 正确按“越低越好”判定 | `test_evaluation_platform.py::test_trustrag_ir_refusal_adversarial_and_ab_compare` |
| `TC-EVAL-012` | 待发布版本质量门禁闭环（达标自动发布，不达标自动驳回清理） | P0 | 开启 `evaluation_enabled=true` | 上传 v1（达标）→ 调用 `/versions/{id}/1/gate`；上传 v2（不达标）→ 调用 `/versions/{id}/2/gate` | v1 评测通过自动排入 `project` 并上线可检索；v2 评测不通过自动 `reject_and_cleanup`，v1 保持唯一可见版本 | `test_evaluation_platform.py::test_version_release_gate_publishes_pass_and_rejects_fail` |
