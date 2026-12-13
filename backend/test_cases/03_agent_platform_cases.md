# 03 · Vector Agent 平台测试用例（Agent 运行时 + 统一 PG 队列 + Skills + Subagents + MCP + Workspace）

[English](03_agent_platform_cases.en.md) · 简体中文

覆盖模块：`agent/service`、`agent/tools`、`agent/subagents`、`agent/workspace`、`agent/web_fetch`、`agent/tasks`、`agent/memory_queue`、`agent/mcp_server`、`agent/os_app`、`api_agent`。

| 用例编号 | 测试场景 | 优先级 | 前置条件 | 核心测试步骤 | 预期结果 | 自动化映射 |
| --- | --- | --- | --- | --- | --- | --- |
| `TC-AGENT-001` | 能力探针与未配置 LLM 时 Fail-Closed | P0 | LLM 未配置 | 调用 `GET /v1/agent/capabilities` 与 `POST /v1/agent/chat` | 能力接口列出全部工具/模式/Subagents；对话接口安全返回 `503` | `test_agent.py::test_agent_capabilities_and_fail_closed_when_llm_unconfigured` |
| `TC-AGENT-002` | `auto` 模式联合调用 RAG + 只读 SQL 工具与重试 | P0 | 知识库有文档 + 已配置外部 PG 连接 | 发起同时涉及知识与数据库查询的对话 | Agent 单回合内完成 RAG 检索与 SQL 查询，最终回答同时附带 `[ref:E#]` 与 `[sql:Q#]` 核验引用 | `test_agent.py::test_agent_rag_and_sql_tool_calling_with_retry_and_citations` |
| `TC-AGENT-003` | `rag_first` 模式与编造引用降级保护 | P0 | 模型输出含不存在的 `[ref:E99]` | 以 `mode="rag_first"` 发起对话 | 服务端核验捕获 `E99`，响应状态强制降级为 `partial` 并返回 `invalid_citations` | `test_agent.py::test_agent_rag_first_mode_and_fabricated_citation_detection` |
| `TC-AGENT-004` | `sql_first` 模式强制只读 SQL 与 SQL 注入拦截 | P0 | 已注册外部数据库白名单表 | 以 `mode="sql_first"` 查询数据，并验证工具层尝试 `DROP TABLE` | 正常查询返回 `[sql:Q1]` 核验引用；写操作 SQL 被网关直接阻断，外库表完整无损 | `test_end_to_end_demo_and_gaps.py::test_agent_sql_first_and_injection_defense` |
| `TC-AGENT-005` | Agent SSE 流式对话事件推送 | P0 | 已配置流式 LLM | 调用 `POST /v1/agent/chat/stream` | 按序推送工具步骤、`delta` 文本分片与包含完整引用账本的 `final` 事件 | `test_agent.py::test_agent_sse_stream_chat` |
| `TC-AGENT-006` | 持久化会话 CRUD 与严格用户隔离（PG `vector_agent` Schema） | P0 | Alice 已发起对话 | 查询/查看/删除 Alice 会话；Bob 尝试访问 Alice `session_id` | Alice 会话完整落库于主库 `vector_agent` Schema；Bob 收到 `404` / 空列表 | `test_agent.py::test_agent_session_and_memory_crud_with_user_isolation` |
| `TC-AGENT-007` | 长期记忆手动 CRUD 与用户隔离 | P0 | Alice 手动新增记忆 | 调用 `POST`/`GET`/`DELETE /v1/agent/memories`，Bob 查询 | 记忆落库且严格按 `user_id` 隔离，删除后立即不可见 | `test_agent.py::test_agent_session_and_memory_crud_with_user_isolation` |
| `TC-AGENT-008` | 渐进式 Skills 加载与清单接口 | P1 | `backend/skills/*/SKILL.md` 存在 | 调用 `GET /v1/agent/skills` 与 `/capabilities` | 准确解析并暴露所有 Skill 元数据（名称、描述），不将全文硬塞首屏上下文 | `test_agent_pro.py::test_skills_and_extended_capabilities` |
| `TC-AGENT-009` | Workspace 文件夹树预览（`knowledge` + `artifacts`） | P0 | Alice 已上传文档并写入 artifact | 调用 `GET /v1/agent/workspace/tree` 与 `GET .../file` | 返回嵌套目录树 JSON，支持按行区间有界预览知识原件与产物文件 | `test_agent_pro.py::test_workspace_tree_preview_write_and_isolation` |
| `TC-AGENT-010` | Workspace 沙箱路径穿越与越权写入防护 | P0 | Alice 尝试 `../escape.txt`、绝对路径及 Bob 读取 Alice 文件 | 调用 `PUT`/`GET`/`DELETE /v1/agent/workspace/file` | 所有路径穿越返回 `422` (`invalid_path`) 拒绝；`knowledge` 不可写；Bob 读取 Alice 产物返回 `404` | `test_end_to_end_demo_and_gaps.py::test_workspace_path_traversal_and_isolation` |
| `TC-AGENT-011` | 外部网页抓取 SSRF 防护与正文提取 | P0 | 目标分别含 `127.0.0.1`、`169.254.169.254` 与合法 HTTPS | 调用 `vector_fetch_webpage` 工具 | 阻断回环、云元数据与私网地址；合法页面剥离脚本样式并安全截断正文 | `test_agent_pro.py::test_web_fetch_ssrf_guard_and_html_extraction` |
| `TC-AGENT-012` | Subagent 专业分工委派与共享证据账本 | P0 | 主 Agent 委派 `knowledge_researcher` | 触发 `vector_delegate_subagent` 工具调用 | Subagent 召回的证据汇入主回合 `VectorTurnLedger`，主 Agent 引用 `[ref:E1]` 核验通过 | `test_agent_pro.py::test_subagent_delegation_shares_ledger_and_citations` |
| `TC-AGENT-013` | `plan` 模式只读探索并落盘计划文档 | P0 | `mode="plan"` 对话请求 | 发起规划任务 | Agent 探索只读上下文、输出结构化执行步骤并将计划文件写入 `artifacts/` | `test_agent_pro.py::test_plan_mode_and_goal_mode_iterative_verification` |
| `TC-AGENT-014` | `goal` 模式自主多轮自检与 `[GOAL_COMPLETE]` 收敛 | P0 | `mode="goal"` 对话请求 | 发起带目标校验的长程任务（首轮缺口 → 次轮补齐） | 首轮未达标时自动注入缺口反馈重试，最终带 `[GOAL_COMPLETE]` 与有效引用收敛 | `test_agent_pro.py::test_plan_mode_and_goal_mode_iterative_verification` |
| `TC-AGENT-015` | PG `SKIP LOCKED` 异步长期记忆提炼队列（不阻塞在线对话） | P0 | `enable_memory=true` 且 Worker 运行中 | 发起对话 → 校验 `processing_jobs` 入队 `kind='memory_extract'` → Worker 执行 `MemoryManager` | 在线对话立即返回；Worker 异步提炼并持久化长期记忆，供后续新会话读取 | `test_agent_pro.py::test_async_memory_queue_and_background_agent_task_queue` |
| `TC-AGENT-016` | PG `SKIP LOCKED` 后台 Agent 任务队列执行与状态查询 | P0 | Worker 运行中 | 调用 `POST /v1/agent/tasks` → 轮询 `GET /v1/agent/tasks/{id}` | 返回 `pending` → Worker 领取执行 → `succeeded` 并持久化完整对话输出 | `test_agent_pro.py::test_async_memory_queue_and_background_agent_task_queue` |
| `TC-AGENT-017` | 后台 Agent 任务取消与跨用户隔离 | P1 | 提交一个尚未被领取的 `pending` 任务 | Alice 调用 `DELETE /v1/agent/tasks/{id}`；Bob 尝试查询/取消 Alice 任务 | 任务安全变为 `cancelled`；Bob 收到 `404` | `test_end_to_end_demo_and_gaps.py::test_agent_background_task_cancel_and_isolation` |
| `TC-AGENT-018` | 双端 MCP（FastMCP Server 暴露工具 + Client 配置解析） | P1 | 已初始化 Platform | 检查 `build_mcp_server` 工具注册与 `mcp_servers_json` 配置加载 | FastMCP Server 正确注册 RAG/SQL/Workspace 工具；Client 配置校验无误 | `test_agent_pro.py::test_mcp_server_mcp_client_config_and_agent_os_team` |
| `TC-AGENT-019` | Agent 运行时 AgentOS 单 Agent 与 Multi-Agent Team 装配冒烟 | P1 | 构建 `create_agent_os_app` | ASGI 请求 `/health`、`/agents`、`/teams` 及 CORS 校验 | 同时注册 `vector-assistant` 与 `vector-team`，CORS 放行本地前端 | `test_agent.py::test_agent_os_app_factory_smoke`<br>`test_agent_pro.py::test_mcp_server_mcp_client_config_and_agent_os_team` |
| `TC-AGENT-020` | 多进程稳定性验收目标 | P1 | PostgreSQL、Qdrant、API、Worker 和场景所需的外部依赖 | 将单轮后端演示作为辅助，重复执行核心场景，另行监测连接、任务和超时 | 验收目标为 100 次场景通过，无连接泄漏、任务阻塞或偶发超时 | 单轮演示辅助：`demo/run_full_demo.py` |
