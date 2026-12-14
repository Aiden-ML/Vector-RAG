# Vector RAG 技术架构

[English](ARCHITECTURE.en.md) · 简体中文

一份文档从上传到出现在最终回答中，依次经过解析脱敏、向量索引、版本发布、混合检索与引用核验五个阶段。数据中台维护不可变原件、文档版本与血缘；检索流水线负责双路召回与可见性过滤；Vector Agent 在同一回合内编排检索证据、只读 SQL 与外部 MCP 工具；评测中台记录全链路轨迹，并支持基于固定版本数据集重放完整问答链路。

排查单次回答的生成过程时，建议先看[检索与问答](#检索与问答)和 [Agent 执行与工具](#agent-执行与工具)；评估模型或参数变更前后的效果差异时，可直接查看[内部回归与外部指标导出](#内部回归与外部指标导出)。

## 代码入口

| 模块 | 代码路径 | 核心职责 |
| --- | --- | --- |
| 导入与发布 | [`worker.py`](../src/vector_rag/worker.py) · [`indexing.py`](../src/vector_rag/indexing.py) | 抢占异步任务、续期租约、推进版本发布与失败清理 |
| 外部库接入 | [`db_sync.py`](../src/vector_rag/db_sync.py) · [`sql_gateway.py`](../src/vector_rag/sql_gateway.py) | 维护复合水位增量同步与行级血缘，基于 AST 白名单校验并执行限流只读查询 |
| 混合检索 | [`rag/`](../src/vector_rag/rag/) | 查询改写、稠密+稀疏混合召回、PostgreSQL 可见性二次核验、重排与引用校验 |
| Agent 运行时 | [`agent/`](../src/vector_rag/agent/) | 会话与长期记忆管理、工具与子智能体编排、四档权限审批及沙箱文件隔离 |
| 评测与遥测 | [`eval_center/`](../src/vector_rag/eval_center/) | 全链路 Span 采集、OTLP 导出、批量指标评分与版本发布质量门禁 |
| 评测 API 和 Worker | [`api_eval.py`](../src/vector_rag/api_eval.py) · [`worker.py`](../src/vector_rag/worker.py) | 提供看板接口、冻结数据集样本并执行队列里的评测实验 |

## 启动

1. 在 `backend/` 目录执行 `docker compose up -d --wait` 启动 PostgreSQL 和 Qdrant。两者分别绑定本机回环端口 `55432` 和 `56333`，通过 Compose 卷持久化。
2. 执行 `uv sync --locked` 安装锁定依赖，并将 `.env.example` 复制为 `.env`。
3. 生成 Fernet 对称加密密钥写入 `VRAG_FERNET_KEY`，同时在 `VRAG_EMBEDDING_*` 中填入兼容 OpenAI 接口的 1024 维 Embedding 服务地址、密钥与模型名：

   ```powershell
   uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

4. 执行数据库迁移：`uv run alembic upgrade head`。
5. 分别启动 `uv run vector-api` 与 `uv run vector-worker`。API 默认监听 `http://127.0.0.1:8000`（OpenAPI 文档位于 `/docs`），两个进程共享同一套 PostgreSQL、Qdrant 与原件存储目录。若采用容器化运行，可执行 `docker compose --profile app up -d --build`，迁移容器执行成功后才会拉起非 root 权限的 API 与 Worker。

### 服务协同与运行期配置

- **评测部署**。看板直接调用 Vector API。启动新版 API 和 Worker 前运行 `alembic upgrade head`，并备份保存了数据集与实验的 PostgreSQL。
- **评测助手**。API 从当前账户的统一目录解析模型，只读取该账户选中的评测汇总。
- **外部连接生命周期**：外部业务数据库在结构探测、查询或同步时按需建连，操作结束后立即释放。外部 MCP 服务同样仅在当轮对话选中或显式点名时打开会话，回合结束即关闭；需常驻运行的 MCP 服务应作为独立 HTTP 服务部署，并在 `librechat.yaml` 中设置 `startup: false` 以跳过网关启动期探测。
- **健康检查与监控指标**：`/health/live` 检查 API 进程存活；`/health/ready` 与 `/health` 同时校验 PostgreSQL 与 Qdrant 集合连通性，任一依赖不可达时返回 HTTP 503。配置 `VRAG_METRICS_TOKEN` 后，Prometheus 可携带 Bearer Token 抓取 `/metrics`（输出不含租户标签的任务与版本状态计数）。容器内连接串通过 `VRAG_CONTAINER_DATABASE_URL` 与 `VRAG_CONTAINER_QDRANT_URL` 覆盖。
- **生产鉴权**：生产环境默认禁用调试头，要求配置 `VRAG_JWT_SECRET`、`VRAG_JWT_ISSUER` 与 `VRAG_JWT_AUDIENCE`。API 校验 HS256 Bearer JWT 中的 `sub`、`exp`、`iss` 与 `aud` 声明，`sub` 仅允许最多 128 位的字母、数字、下划线或连字符。仅在开发或测试环境显式开启 `VRAG_ALLOW_DEBUG_HEADER=true` 时才接受 `X-User-ID`（一旦请求携带了 `Authorization: Bearer` 头，API 始终强制验证 JWT）。

## 存储与发布

| 存储介质 | 存放内容 |
| --- | --- |
| PostgreSQL 16（`vector_rag`） | 数据源、外部库加密连接串与缓存 Schema、文档版本、清洗报告、父子块元数据、`staged_rows`、增量水位、任务队列状态与 SQL 审计记录 |
| Qdrant（`vector_chunks`） | 1024 维 Cosine 稠密向量与 BM25 稀疏向量。对元数据中的账户、文档、版本和发布状态建索引 |
| 本地对象存储（`./data/originals`） | 按 `{user_id}/{sha256}` 寻址的不可变原件；Windows 文件系统下对含大写字母的用户 ID 采用可逆编码目录，保持大小写租户隔离 |

### 版本推进与一致性协议

- **串行化版本分配**：上传或重建文档时，PostgreSQL 咨询锁（Advisory Lock）按「用户 + 数据源 + 逻辑路径」串行化版本号分配，并在同一事务内写入原件记录、文档版本与索引任务。开启精确去重（`deduplicate=true`）时，若新上传文件的 SHA-256 与最新版本一致则直接复用现有版本；调用重建接口（`/rebuild`）始终分配新版本号。
- **租约抢占与两阶段发布**：Worker 通过 `FOR UPDATE SKIP LOCKED` 抢占任务，每次领取递增 `fencing_token` 并由后台心跳协程续期租约，超时未续期的任务可被其他 Worker 接管。会话级文档锁串行化同一文档的 Qdrant 写入、版本切换与删除：
  1. **索引阶段**：向 Qdrant 分批写入处于未激活状态的子块向量（每批校验租约与文档状态，调用 Qdrant 前先提交 PG 事务避免长连接占用），在 PostgreSQL 记录清洗报告、血缘并派生独立的 `project` 发布任务；若索引终态失败，自动派生该版本的向量清理任务。
  2. **发布阶段**：先将新版 Qdrant 子块标记为激活，再提交 PostgreSQL 的 `active_version`，最后清理旧版本的激活标记。即便旧版清理中途失败也可安全重试，已提交的新版保持可检索；窗口期内 Qdrant 若同时返回新旧候选，由检索层的 PostgreSQL 可见性校验精确过滤。
  3. **软删除**：先在同一事务内写入 PostgreSQL 墓碑状态并取消待执行任务，再交由异步清理任务移除 Qdrant 向量。
- **解析、脱敏与向量复用**：Markdown 按标题层级切分并保留完整围栏代码块；源代码通过 Tree-sitter AST 提取完整函数与类符号作为父块；PDF 从文本层提取内容并保留 1-based 物理页码。空文件、损坏文件、超限文件或有效字符占比过低的噪声文本会被质量门禁拒绝，同时保留原件与清洗拒绝记录。父子块入库前统一执行敏感信息脱敏（如 PEM 私钥、密钥口令等）；版本迭代时若脱敏后子块哈希与 Embedding 配置未变，直接复用上一活动版本的稠密向量。
- **历史私钥巡检与隔离**：执行 `uv run vector-redact-index` 可扫描早期索引中包含 PEM 私钥标记的版本数量；显式传入 `--apply` 时会隔离受影响版本、隐藏对应父块并排入向量清理任务。若被隔离的是当前活动版本，可基于保留原件调用重建接口恢复检索。

## 检索与问答

检索与问答模块位于 `src/vector_rag/rag/`，由四阶段异步流水线与后置引用核验器组成：

1. **查询改写（`VectorQueryRewriter`）**：可选调用当前模型 对原始提问做检索改写；未配置模型或上游调用失败时自动回退至原查询并记录 `warnings`。
2. **召回（`VectorQdrantHybridRetriever`）**：同一索引支持稠密、BM25、混合和混合加图检索。查询组件下推账户、发布状态和来源过滤。图召回沿当前有效关系查找既有切片，再用 RRF 与文档候选合并。
3. **可见性二次核验与父块回填（`VectorVisibilityHydrator`）**：调用 [`visibility.py`](../src/vector_rag/core/visibility.py) 的 `visible_chunk_ids` 回查 PostgreSQL 当前活动已发布版本，剔除软删除或版本切换在途的陈旧候选，并批量回填 `ParentChunk` 完整上下文与行列/页码定位。
4. **精排与拒答门槛（`VectorReranker`）**：默认调用服务端配置的本地 `Qwen/Qwen3-Reranker-0.6B`；若当前账户在 `/v1/models/rerank` 下保存了外部重排端点，检索阶段会在单次请求内通过 `use_rerank_override` 切换至该端点，退出请求后自动恢复默认，不影响其他账户。客户端同时支持 OpenAI / Jina 兼容的 `/rerank` 协议与阿里云百炼 DashScope 原生 `/text-rerank` 协议。图候选会把核验后的关系路径与原文一并送入重排，返回时保留原有切片和引用。配置了 `VRAG_RERANK_ABSTENTION_THRESHOLD` 时，若 Top-1 精排分低于阈值，整组检索结果直接转为 `insufficient_evidence` 并附带 `below_rerank_threshold`，避免把无关文档送给生成模型。

默认从 BGE-M3 稠密索引和 BM25 各取 50 条，按 RRF 融合保留 50 条。过滤不可见版本后，精排返回前 10 条。默认关闭图检索与查询改写。生成和可选的查询改写优先使用账户默认模型，未设置时回落到服务端的 `VRAG_LLM_*`；针对只接受固定采样温度的模型（如 `kimi-k3*`），客户端会自动将 `temperature` 规整为 `1.0`。

[启用本地事实核验](../../docs/environment.md#在精排后启用本地事实核验)后，`/v1/rag/answer` 与流式问答共用[事实核验流程](../src/vector_rag/rag/facts.py)。`FactModel` 根据本地目录的 `config.json` 自动识别模型形态：既可直接加载标准三分类 NLI 模型（如支持中英文的 `mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`，先做篇章级三分类与 `0.50` 置信度底线过滤，再对非拒答文档逐句打分抽原句），也兼容原有的 Longformer 联合分类检查点。模型在首次推理时按需加载，运行期间不访问远端仓库。

- **核验论断**：将陈述句传给 `answer_mode=verify_claim`。核验器逐篇评估最多十条可见片段，判断支持、反驳或证据不足并筛选关键原句。只有方向明确且有原文支撑时，回答模型才会收到题干、来源编号、标题、初判与引句；来源冲突、缺少合格引句或两次判断不一致时直接返回 `INSUFFICIENT`。
- **开放问答**：回答模型先从可见片段提炼最多三条待核论断，经核验器筛出原句后再由回答模型选取来源编号，服务端据此还原原文与引用。Agent 的知识库工具同样先过筛选，最终回答发布前再做引用核对。

未启用本地事实核验时，系统沿用以下流程。

在问答生成阶段（`VectorPromptBuilder` + `VectorCitationVerifier`），若无可见证据则直接返回 `status=insufficient_evidence`，不发起大模型调用；有证据时要求模型使用 `[ref:E1]` 格式做内联引用，服务端逐一校验引用编号是否属于本轮真实召回集合。若检测到编造编号或缺失引用，响应状态自动降级为 `partial`，并在 `invalid_citations` 与 `warnings` 中列出异常项。

| 接口路径 | 用途 |
| --- | --- |
| `GET /v1/rag/capabilities` | 查询 Vector 检索模式、流水线节点和嵌入、精排及生成模型状态 |
| `POST /v1/rag/search` | 执行混合、稠密或稀疏检索，返回带 `ref_id`、父块正文、`locator` 定位及分段耗时的检索结果 |
| `POST /v1/rag/answer` | 同步执行检索与带引用核验的生成问答 |
| `POST /v1/rag/answer/stream` | SSE 流式问答，按序推送 `evidences`、`delta` 文本分片与包含核验结果的 `final` 事件 |
| `GET/PUT/DELETE /v1/models/rerank` | 查询、保存或重置当前账户的外部重排模型配置（API Key 经 Fernet 加密存库） |
| `POST /v1/models/rerank/discover`、`POST .../probe` | 自动探测外部端点下的可用 Rerank 模型列表，或发送样例重排请求验证连通与延迟 |

## Agent 执行与工具

Vector Agent 位于 `src/vector_rag/agent/`，与主服务共用同一个 PostgreSQL 实例与 `SKIP LOCKED` 任务队列：

- **会话存储与异步长期记忆**：在主库独立的 `vector_agent` Schema 下维护会话（`vector_agent_sessions`）、跨会话记忆（`vector_agent_memories`）与审批记录（`vector_agent_approvals`）。在线对话直接读取已有记忆注入上下文，不阻塞等待记忆提炼；回合结束后向 `processing_jobs` 投递 `kind='memory_extract'` 任务，由 `vector-worker` 异步调用运行时 `MemoryManager` 提炼并持久化长期记忆。
- **后台长任务队列与预算控制**：`POST /v1/agent/tasks` 将长耗时对话或规划任务以 `kind='agent_task'` 入队执行，支持租约续期、fencing 防并发覆盖、状态轮询与取消。每轮对话受工具步数上限与模型调用次数/总耗时预算（`_TurnBudget`）双重约束。
- **服务端身份绑定的工具集与子智能体**：所有工具均由服务端闭包绑定当前 `user_id`，涵盖知识库混合检索、外部库连接发现/Schema 探测/只读 SQL 执行、用户隔离工作区读写（`knowledge` 只读视图 + `artifacts` 沙箱目录）、带公网地址校验的网页正文抓取（`vector_fetch_webpage`），以及三类角色子智能体委派（`knowledge_researcher`、`data_analyst`、`report_writer`）。子智能体上下文相互独立，但与父回合共享证据账本（`VectorTurnLedger`）与调用预算。
- **显式指令调用与会话分支**：输入支持通过 `@kb:<id>`、`@db:<id>` 限定本轮检索或查库范围，通过 `@subagent` 指定专家角色，通过 `/skill:<name>` 注入 `backend/skills/*/SKILL.md` 完整操作规程，或通过 `/mcp:<server>` 按需开启指定外部 MCP 服务。支持从任意历史轮次派生独立会话分支。
- **五种运行模式**：`auto`（常规工具循环）、`rag_first`（预检索注入）、`sql_first`（预注入可用库表）、`plan`（先以只读工具探索并在 `artifacts/plans/` 落盘结构化步骤，可仅规划或继续执行）以及 `goal`（多轮自治迭代，逐轮校验 `[GOAL_COMPLETE]` 标记与引用有效性，未达标时自动注入缺口反馈重试）。
- **四档权限控制、人工审批（HITL）与输入护栏**：基于运行时的 `Function.requires_confirmation`、`ApprovalType` 与 `acontinue_run` 提供四档权限模式：`ask_every`（全部审批）、`default`（内部只读免审）、`auto`（内外只读免审，写入/委派/外部 MCP 需审批；前端界面默认档位）和 `full_auto`（自动放行；API 请求字段默认值）。输入侧挂载 `PromptInjectionGuardrail` 与 `PIIDetectionGuardrail(mask_pii=True)`（触发拦截返回 HTTP 422 `guardrail_blocked`），并支持通过 `VRAG_AGENT_COMPRESS_TOOL_RESULTS` 开启工具结果压缩。只读 SQL 网关、多租户归属校验、工作区路径沙箱与网页地址过滤在所有权限档位下均强制生效。
- **双向 MCP 与可选运行时入口**：既可通过客户端桥接按需连接外部 MCP 服务，也可通过 `uv run vector-mcp` 将 Vector 的检索、SQL 与工作区能力暴露为标准 MCP Server；另提供可选的 `uv run vector-agent-os`（端口 `7777`）用于本地单用户调试单 Agent 与多 Agent Team。

| 接口路径 | 用途 |
| --- | --- |
| `GET /v1/agent/capabilities`、`/skills`、`/invocations` | 查询可用工具、执行模式、子智能体、本地 Skill 清单及当前账户可调用的 `@` / `/` 资源目录 |
| `GET /v1/agent/permissions` | 查询四档权限策略、工具风险分级、护栏状态与底层安全边界说明 |
| `POST /v1/agent/chat`、`/chat/stream` | 同步或 SSE 流式执行有状态对话（触发审批暂停时返回或推送 `approval_required`） |
| `POST /v1/agent/runs/{run_id}/continue` | 提交批准或拒绝决定，恢复处于暂停等待审批状态的运行回合 |
| `POST/GET /v1/agent/tasks`、`GET/DELETE .../tasks/{id}` | 提交、轮询或取消后台异步 Agent 任务 |
| `GET /v1/agent/workspace/tree`、`GET/PUT/DELETE .../workspace/file` | 浏览工作区目录树（`knowledge` + `artifacts`），读取知识原件或管理沙箱产物文件 |
| `GET /v1/agent/sessions`、`GET/DELETE .../sessions/{id}` | 查询或删除当前账户的持久化会话历史 |
| `POST .../sessions/{id}/branch`、`GET .../sessions/{id}/branches` | 从指定历史轮次派生新会话分支，或分页查询子分支列表 |
| `GET/POST /v1/agent/memories`、`DELETE .../memories/{id}` | 查询、手动写入或删除当前账户的跨会话长期记忆 |

## 评测与运行追踪

评测与可观测模块位于 `src/vector_rag/eval_center/`，在 PostgreSQL 的 `vector_traces` 与 `vector_eval_runs` 表中持久化运行轨迹和评测记录，同时支持 SSE 实时流推送与 OpenTelemetry 标准协议导出：

- **全链路自动埋点与实时推送**：`/v1/rag/*` 与 `/v1/agent/*` 的同步及流式请求均自动记录父子 Span（覆盖查询改写、向量化、Qdrant 召回、PG 可见性核验、重排、模型生成、工具调用与引用校验），计算 `citation_accuracy`、`context_coverage`、`retrieval_hit` 与 `overall_score`，写入 `vector_traces` 并通过 `GET /v1/eval/telemetry/stream` 向监控看板实时推送新增轨迹。
- **外部指标中继**。启用后导出耗时、状态和计数。图检索增加记录候选数与耗时的子 Span。
- **多维批量评测与版本发布门禁**：内置检索排序指标（`Recall@K`、`MRR`、`NDCG@K`）、中英文生成对齐指标（`EM`、`Token F1`、`ROUGE-L`）、安全与可信度指标（无证据拒答率 `negative_rejection_rate`、对抗注入攻击成功率 `attack_success_rate` 与防御率 `attack_defense_rate`）以及可选的模型裁判打分（`faithfulness`、`answer_relevancy`、`context_precision`、`context_recall`）。支持同步执行或交由 PostgreSQL 异步队列批量运行，提供两次实验的指标与延迟 A/B 对比，并可通过质量门禁接口决定 `evaluating` 候选文档版本是自动发布上线还是驳回清理。

| 接口路径 | 用途 |
| --- | --- |
| `GET /v1/eval/capabilities` | 查询评测引擎版本、OTLP 导出状态、实时流端点与受支持的评分指标清单 |
| `GET /v1/eval/telemetry/summary` | 聚合指定时间窗口内的运行统计（p50/p95 延迟、成功率、Token 用量、平均引用准确率与链路分布） |
| `GET /v1/eval/telemetry/traces`、`GET .../traces/{id}` | 分页查询运行轨迹列表，或查看单条轨迹的完整子 Span 详情 |
| `GET /v1/eval/telemetry/stream` | 订阅实时遥测 SSE 流（首包发送当前 `snapshot`，后续推送当前账户新增的 `trace` 事件） |
| `POST/GET /v1/eval/runs`、`GET .../runs/{eval_id}` | 发起同步或异步队列批量评测，查询汇总得分与逐样本诊断结果 |
| `GET /v1/eval/compare?run_a=...&run_b=...` | 对比两次评测实验的各项指标变化与延迟差异，自动标注提升项与退化项 |
| `POST /v1/eval/versions/{doc_id}/{version}/gate` | 对处于 `evaluating` 状态的待发布文档版本执行门禁校验，通过则排入发布，未通过则驳回并清理候选向量 |

### 内部回归与外部指标导出

通过 `POST /v1/eval/datasets` 保存数据集快照，再通过 `POST /v1/eval/datasets/{id}/runs` 提交实验。Worker 通过 RAG 或 Agent 的正常路径执行样本，运行记录保留数据集 ID 供后续对照。

用 `POST /v1/rag/relationships` 登记已核实的关系，证据填写现有 `doc_id`、`version` 和 `chunk_id`。可通过 `entity_aliases` 为关系起点登记中英文名称或简称。补交同一关系时，传空数组可清除已有别名，省略字段会沿用已有值。

在知识库召回测试中选择「混合 + 图召回」，或向 API 传入 `mode=hybrid_graph`。检索优先匹配业务编号和唯一别名，再尝试从已有相似切片定位起点。同名实体无法区分时回到文档检索。PostgreSQL 按权限和活动版本校验每一跳，最多查两跳。请求启用 `use_rerank` 且已配置精排服务时，逐跳用现有精排器对候选关系排序。结果经 `graph_path` 返回证据链，复用原有 Qdrant 切片和向量。

具备管理权限的账户可在评测看板配置外部监控连接。启用[外部指标导出](../../docs/environment.md#启用外部指标导出)后，网关通过 OpenTelemetry 中继上报运行耗时、状态与调用计数（不含用户输入与回答正文）；包含问答原文的完整轨迹仍在内部评测看板查看。

## 数据中台与 RAG 交接契约

- **版本状态机**：常规流程按 `pending → processing → published` 流转。开启 `VRAG_EVALUATION_ENABLED=true` 并配置 `VRAG_EVALUATION_TOKEN` 后，完成向量写入的候选版本先进入 `evaluating` 状态；外部评测器携带所有者凭据与 `X-Evaluation-Token` 请求 `POST /v1/data/documents/{id}/versions/{version}/evaluation` 提交 `evaluation_id` 与 `passed`，通过后才排入 `project` 发布任务，驳回则保留原活动版本并清理候选向量。
- **确定性块标识**：父块与子块均采用确定性标识，其中子块 UUIDv5 由 `user_id`、`doc_id`、`version` 及从 0 开始的块序号共同派生。
- **向量 Payload 与定位结构**：Qdrant Payload 包含 `user_id`、`source_id`、`source_type`、`doc_id`、`version`、`is_active`、`status`、`parent_id`、`chunk_id`、`content`（脱敏后文本）、`content_hash` 与 `locator`。`locator` 包含 `file_path`、`heading`、`page_number`、`line_start` 与 `line_end`（行号与页码均从 1 开始）。
- **血缘追溯**：血缘接口返回数据源、原件哈希、版本号、清洗报告、父子块记录及目标 Qdrant 集合；来自数据库同步的文档额外记录连接 ID、连接配置修订号（`revision`）、源表名与行身份哈希。

## 数据中台 API 入口

数据管理接口统一挂载在 `/v1/data` 前缀下。错误响应均包含 `code`、`message` 与 `request_id`。列表接口采用 `offset` / `limit` 分页（默认每页 50 条）；数据源、文档、版本与外部连接列表传入 `include_total=true` 时返回 `{"items": [...], "total": N}`。

| 接口路径 | 用途 |
| --- | --- |
| `/sources`、`/sources/{id}` | 创建、查询、重命名或删除数据源（类型支持 `file`、`code`、`database`） |
| `POST /sources/{id}/documents` | Multipart 上传文件，支持可选相对路径 `path` 与精确去重 `deduplicate`，返回文档、版本号与任务 ID |
| `/documents`、`/documents/{id}/versions` | 分页查询文档与版本列表（支持按 `source_id`、`source_type`、`status`、`keyword` 过滤） |
| `/documents/{id}/versions/{version}/cleaning-report`、`/lineage`、`/parents/{parent_id}` | 查询版本清洗报告、数据血缘、块定位及当前账户有权访问的父块正文 |
| `POST /documents/{id}/rebuild`、`DELETE /documents/{id}` | 基于已存原件重建新版本，或软删除文档并异步清理向量 |
| `/jobs/{id}`、`POST /jobs/{id}/retry` | 查询异步任务状态，或重试因临时故障中断的任务（被质量门禁拒绝的文件须修正后重新上传） |
| `/db-connections`、`/db-connections/{id}` | 管理外部数据库连接；`dsn` 为只写字段，落盘采用 Fernet 加密，读取响应永不回显 |
| `/db-connections/{id}/schema`、`POST .../probe` | 读取缓存的表结构或重新探测外部库（传 `?refresh=true` 强制刷新） |
| `POST /db-connections/{id}/sync`、`POST .../query` | 调度水位增量同步任务，或在线执行单条只读 `SELECT` 查询 |
| `/dashboard/overview`、`/dashboard/jobs` | 查看个人资产概览、任务状态与失败率、清洗统计、增量向量复用节省量及近 24 小时 SQL 审计统计 |

本地目录批量导入可使用 `vector-import` CLI（生产环境通过当前进程环境变量 `VRAG_IMPORT_TOKEN` 传入 JWT；本地开发环境开启调试头后可使用 `--debug-user`）：

```powershell
$headers = @{ 'X-User-ID' = 'alice' }
$source = Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/data/sources -Method Post -Headers $headers -ContentType application/json -Body '{"name":"知识文档","kind":"file"}'
uv run vector-import .\my-docs $source.id --debug-user alice
```

注册外部业务数据库连接示例（生产环境中密码应由客户端安全注入，并为连接账号仅授予目标表的只读权限）：

```json
{
  "name": "业务订单库",
  "dsn": "postgresql://reader:replace-me@db.example.com:5432/sales",
  "tables": [{"schema_name": "public", "table_name": "orders", "watermark": "updated_at"}]
}
```

### 外部数据库同步与只读 SQL 网关边界

- **增量同步与批次布局**：创建 `database` 类型数据源后，向同步接口提交 `source_id`、`schema_name` 与 `table_name`。同步器采用「递增水位 + 主键」复合字典序游标分页，确保同一时间戳存在多行时不漏行。新数据源默认将最多 200 行合并为单个批次文档入库，同时在文档内按行保留父块与主键摘要定位；旧有按单行建档的数据源继续保持原文档标识，如需切换为批次布局可新建数据源重新同步。
- **删除对账（`reconcile_deleted: true`）**：开启后在同步末尾额外拉取最多 20 万个主键的只读快照，从新批次版本中剔除源表已删除的行；若整批均被删除则自动转为墓碑清理。
- **SQL 安全网关与并发撤销保护**：在线查询由 AST 解析器校验单条只读 `SELECT` 与表/函数白名单，并在驱动层开启只读事务，强制限制源端语句超时 5 秒、单次最多返回 200 行且响应体积不超过 4 MiB。放行的查询将字面量替换为占位符后写入审计表，被拒语句仅记录哈希摘要。删除数据源或连接会在同一主库事务中取消在途同步任务；外部 Schema 探测与只读查询期间不占用主库事务连接，返回结果前会重校连接 `revision`，若连接在查询期间已被修改或删除则直接丢弃结果。
- **网络与传输安全**：默认拒绝访问私网地址，需接入内网业务库时须在 `VRAG_EXTERNAL_DB_CIDRS` 中显式放行目标网段，并在生产环境开启 TLS 证书校验。Agent 的网页抓取工具同样要求目标域名解析至允许访问的公网地址；若本地网络代理将公网域名解析为保留地址，交付验收时请切换至返回真实公网 IP 的网络环境。

## 验证

在 `backend/` 下依次运行静态检查、迁移一致性校验与测试套件：

```powershell
uv run ruff check
uv run ruff format --check
uv run alembic check
uv run pytest
```

- 配置 `VRAG_TEST_DATABASE_URL` 与 `VRAG_TEST_QDRANT_URL` 后启用真实 PostgreSQL 与 Qdrant 集成测试（测试数据库账号需具备 `CREATE SCHEMA` 权限以便隔离临时测试数据）。
- 配置 `VRAG_TEST_POSTGRES_DSN` 或 `VRAG_TEST_MYSQL_DSN` 可额外启用外部数据库方言测试（仅指向可丢弃的测试库，用例会自动创建并清理临时表）。
- 自动化测试通过本地兼容 OpenAI 协议的测试桩注入确定性向量与模型响应，并精确校验实际发起的块嵌入请求数；生产部署需配置真实的 Embedding 与大模型服务。
