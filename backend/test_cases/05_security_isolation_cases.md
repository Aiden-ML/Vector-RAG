# 05 · 安全、鉴权与多租户隔离测试用例（Security & Isolation）

[English](05_security_isolation_cases.en.md) · 简体中文

覆盖模块：`core/auth`、`core/config`、`core/security`、`main`、`remediation`、`metrics`。

| 用例编号 | 测试场景 | 优先级 | 前置条件 | 核心测试步骤 | 预期结果 | 自动化映射 |
| --- | --- | --- | --- | --- | --- | --- |
| `TC-SEC-001` | 生产环境启动期禁止开启调试头或缺失 JWT 签名密钥 | P0 | `environment="production"` | 尝试配置 `allow_debug_header=true` 或缺失 `jwt_secret` | 应用初始化直接拒绝启动，防止配置失误导致无鉴权裸奔 | `test_contracts.py::test_production_refuses_debug_or_missing_signing_secret` |
| `TC-SEC-002` | 生产环境严格校验 HS256 JWT（`iss`/`aud`/`exp`/`sub`）并拒收 `X-User-ID` | P0 | `allow_debug_header=false` + HS256 Secret | 分别携带错误 `iss`/过期 Token/仅 `X-User-ID` 请求受保护接口 | 全部返回 `401 Unauthorized`；仅合法签名的 Bearer JWT 放行 | `test_contracts.py::test_production_jwt_rejects_bad_issuer_and_debug_header` |
| `TC-SEC-003` | 分块传输请求体大小上限防护（Chunked Body Limit） | P1 | 配置最大上传字节限制 | 以无 `Content-Length` 的流式分块方式发送超限请求体 | 中间件实时累加字节并提前返回 `413`，防止 OOM 拒绝服务 | `test_contracts.py::test_request_limit_applies_to_chunked_bodies` |
| `TC-SEC-004` | 健康检查存活（`/health/live`）与就绪（`/health/ready`）分离 | P1 | 模拟 Qdrant 不可达 | 分别调用 `/health/live` 与 `/health/ready` | `/health/live` 返回 `200`；`/health/ready` 返回 `503` | `test_contracts.py::test_health_separates_liveness_from_qdrant_readiness` |
| `TC-SEC-005` | Prometheus `/metrics` 端点 Bearer 鉴权且不泄露租户标签 | P1 | 配置 `metrics_token` | 无 Token、错误 Token 与合法 Token 请求 `/metrics` | 无/错 Token 返回 `401`；合法 Token 返回指标且不含任何 `user_id` 标签 | `test_release_gaps.py::test_optional_page_totals_and_authenticated_metrics` |
| `TC-SEC-006` | 外部数据库连接串 Fernet 静态加密与只写保护 | P0 | 创建外部数据库连接 | 检查数据库落盘密文及 `GET /v1/data/db-connections` 响应 | PG 仅存储 Fernet 密文；任何 GET 响应绝不回显明文 DSN 或密码 | `test_database.py::test_external_end_to_end` |
| `TC-SEC-007` | 历史索引含私钥应急清理工具（`vector-redact-index`） | P0 | 历史数据中存在未脱敏含 PEM 私钥版本 | 先 dry-run 审计，再加 `--apply` 执行清理 | 仅隔离受影响版本、隐藏其父块并排入向量清理，不影响同文档健康版本 | `test_release_gaps.py::test_historical_key_remediation_quarantines_and_erases_only_affected_version` |
| `TC-SEC-008` | 外部评测回调门禁双凭据校验（所有者 + `X-Evaluation-Token`） | P0 | 开启 `evaluation_enabled=true` | 缺/错 `X-Evaluation-Token` 提交评估结果 vs 合法提交 | 错 Token 拒收；合法凭据按 `passed` 排入发布或拒绝清理 | `test_release_gaps.py::test_evaluation_gate_allows_and_rejects_before_activation` |
| `TC-SEC-009` | 全 4 大中台跨用户数据隔离（Data / RAG / Agent / Eval / Telemetry） | P0 | Alice 已拥有文档、外库、会话、记忆、产物、评测与 Trace | Bob 使用自身合法凭据尝试遍历或按 UUID 访问 Alice 全部资源 | 列表接口全部返回 `[]`，单资源 ID 全部返回 `404`，零跨租户泄露 | `test_end_to_end_demo_and_gaps.py::test_full_four_pillar_cross_user_isolation` |
| `TC-SEC-010` | Agent Workspace 路径穿越与只读知识库防篡改 | P0 | Alice 尝试 `../`、绝对路径或越界删除 | 调用 `/v1/agent/workspace/file` 读写删除接口 | 严格限制在 `{user_id}/artifacts/` 沙箱内，任何越界请求返回 `422` (`invalid_path`) | `test_end_to_end_demo_and_gaps.py::test_workspace_path_traversal_and_isolation` |
