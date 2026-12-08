# Vector 数据中台

Vector 把文件、源码以及用户授权的外部数据库行转换为带版本、出处和质量报告的检索资产。Haystack 使用同一套向量编码器和可见性约定，Letta 可以调用只读 SQL 网关，Ragas 和 Phoenix 可以使用版本血缘和看板统计。

## 上游复用

| 通道 | 上游接口 | Vector 实现 |
| --- | --- | --- |
| 文件和代码 | CocoIndex 1.4 的 `RecursiveSplitter`。接入方式参考工作区 `cocoindex/examples/code_embedding` | 适配 Markdown、Tree-sitter 和 PDF 的父块与定位字段，把子块交给同一条发布管道 |
| 外部数据库 | dlt 1.33 的 `sources.sql_database.sql_table` 和 `sources.incremental` | 复用反射、流式读取及增量游标处理。把每页行、原件引用、文档任务和水位写入同一个 PostgreSQL 事务 |
| SQL 网关 | SQLGlot 的方言解析器和查询作用域检查 | 加入用户白名单、源端只读会话、行数上限和审计 |

六个上游参考仓库独立保留。Vector 通过 `uv.lock` 固定依赖版本，运行时从已安装的包导入公开接口。上游包保留自身名称、版本及许可证。

## 启动

1. 在 `backend/` 运行 `docker compose up -d --wait`，启动 PostgreSQL 16 和 Qdrant。Compose 开发端口为 `55432` 和 `56333`，只绑定回环地址。
2. 运行 `uv sync --locked`。把 `.env.example` 复制到 `.env`。
3. 用下列命令生成 Fernet 密钥，把输出填入 `VRAG_FERNET_KEY`。把兼容 OpenAI 的 Embedding 服务地址、API Key 和实际支持的 1024 维模型填入对应的 `VRAG_EMBEDDING_*` 字段。

   ```powershell
   uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

4. 运行 `uv run alembic upgrade head`。
5. 分别运行 `uv run vector-api` 和 `uv run vector-worker`。API 默认监听 `http://127.0.0.1:8000`，接口文档路径为 `/docs`。API 与 Worker 使用同一个 PostgreSQL、Qdrant 和原件目录。需要使用容器部署时运行 `docker compose --profile app up -d --build`，迁移服务成功后才启动非 root 的 API 和 Worker。

`/health/live` 检查 API 进程能否响应。`/health/ready` 和 `/health` 检查 PostgreSQL 与 Qdrant 集合可用性，依赖不可用时返回 HTTP 503。

配置 `VRAG_METRICS_TOKEN` 后，Prometheus 可以携带 Bearer Token 抓取 `/metrics`，获取无租户标签的任务和版本状态计数。容器内连接通过 `VRAG_CONTAINER_DATABASE_URL`、`VRAG_CONTAINER_QDRANT_URL` 配置。

生产环境默认关闭调试头。配置 `VRAG_JWT_SECRET`、`VRAG_JWT_ISSUER` 和 `VRAG_JWT_AUDIENCE`。签发 HS256 JWT 时包含 `sub`、`exp`、`iss` 和 `aud`，通过 `Authorization: Bearer ...` 使用。令牌主体使用最多 128 字符的字母、数字、下划线和连字符。开发或测试环境显式开启 `VRAG_ALLOW_DEBUG_HEADER` 后，可以用 `X-User-ID`。若发送了 Bearer 头，API 始终验证该令牌。

## 存储与发布

| 存储 | 内容 |
| --- | --- |
| PostgreSQL 16 · `vector_rag` | 数据源、外部连接密文、缓存 Schema、版本、清洗报告、父块、子块索引元数据、`staged_rows`、`watermarks`、处理任务与 SQL 审计 |
| Qdrant · `enterprise_chunks` | 1024 维 Cosine `dense` 和 `bm25` 稀疏向量。为 `user_id`、`doc_id`、`version`、`status`、`is_active` 建立 payload 索引 |
| ObjectStore · `./data/originals` | 按 `{user_id}/{sha256}` 寻址的不可变原件。Windows 下包含大写字母的用户 ID 使用可逆目录编码，保留大小写隔离 |

上传或重建时，PG advisory lock 按用户、来源和逻辑路径串行化版本分配。同一事务记录原件、文档版本和索引任务。开启精确去重时，同一逻辑文档上传与最新版本相同的 SHA256 返回该版本。重建始终创建新版本。

Worker 使用 `FOR UPDATE SKIP LOCKED` 领取任务。每次领取递增 `fencing_token` 并延长租约，过期任务可接管。文档锁串行化 Qdrant 写入、可见版本切换和删除。索引任务首先写入不可检索的子块，并在 PG 记录清洗结果、血缘和独立的发布任务。发布任务先激活新版 Qdrant 子块，再提交 PG 的 `active_version`。PG 提交成功后才清理旧版的活动标记。旧版清理失败时，任务可以继续重试，已发布的新版保持可检索。Qdrant 可能暂时返回多个候选版本，检索端按 PG 的活动版本核验。软删除先提交 PG 墓碑并取消待运行任务，再由独立任务清理 Qdrant。

清洗报告记录命中规则、数量和拒绝原因。Markdown 按标题及完整代码块处理，源码的父块保留 AST 中的完整符号，PDF 定位保留物理页码。PDF 通过文本层读取。空文件、解析失败、超限和低质量文本保留原件与拒绝记录。父块和子块保存脱敏后的文本。增量处理基于脱敏后子块哈希和 Embedding 配置复用上一活动版本的向量，并合并本次版本内的重复输入。

索引写入以批为单位核验租约及文档状态。调用 Qdrant 前提交 PostgreSQL 事务，用会话级文档锁保持写入顺序。每个 Worker 使用两个主库连接，分别供作业和租约续期使用。某一版索引任务最终失败时，Worker 调度该版本自己的清理任务。清理任务可以重试，直到移除已写入的部分子块。

对早期索引，`uv run vector-redact-index` 仅报告含 PEM 私钥标记的版本数量。显式加 `--apply` 会隔离受影响版本、隐藏其父块，并排入该版本的向量清理任务。若受影响版本正在提供检索，需用保留的原件重建后恢复该文档的检索。

## RAG 能力封装（Vector RAG · Haystack + Qdrant）

Vector RAG 位于 `src/vector_rag/rag/`，使用 Haystack `AsyncPipeline` 串联四个 Vector 异步组件，不向调用方暴露 Haystack 或 Qdrant 原始对象：

1. **`VectorQueryRewriter`**：可选通过兼容 OpenAI 的 `VRAG_LLM_*` 对问题做检索改写；未配置或上游异常时自动回退原查询并记录 `warnings`。
2. **`VectorQdrantHybridRetriever`**：直接复用 [embeddings.py](../src/vector_rag/core/embeddings.py) 的 `EmbeddingClient.embed`（1024 维 Cosine）与 `SparseEncoder.query`（BM25），在 Qdrant 强制下推 `user_id`、`status=published`、`is_active=true` 及可选 `source_ids`/`source_types`/`doc_ids` 过滤，支持 `hybrid`（RRF 融合）、`dense`、`sparse` 三种检索模式。
3. **`VectorVisibilityHydrator`**：调用 [visibility.py](../src/vector_rag/core/visibility.py) 的 `visible_chunk_ids` 回查 PostgreSQL 当前活动已发布版本，剔除软删除或版本切换在途的脏候选，并批量回填 `ParentChunk` 完整上下文与定位。
4. **`VectorReranker`**：可选调用兼容 `/rerank` 的 `VRAG_RERANK_*` 服务精排，未配置或上游故障时安全回退 RRF 排序并附带告警，统一执行 `min_score` 与 `top_k` 截断。

问答生成层由 `VectorPromptBuilder` 与 `VectorCitationVerifier` 组成：检索无可见证据时直接返回 `status=insufficient_evidence`（不调 LLM）；有证据时要求模型以 `[ref:E1]` 格式内联标注引用，服务端核验每个引用必须属于真实召回集合，若存在编造引用或缺失引用则将 `status` 降级为 `partial` 并列出 `invalid_citations` 与 `warnings`。

| 路径 | 用法 |
| --- | --- |
| `GET /v1/rag/capabilities` | 查看当前已启用的 Vector RAG 引擎版本、检索模式、Embedding/Rerank/LLM 状态与 Haystack 流水线节点（不含密钥） |
| `POST /v1/rag/search` | 执行混合/稠密/稀疏检索，返回带 `ref_id`、父块正文、精确 `locator` 和耗时 `trace` 的 `VectorSearchResponse` |
| `POST /v1/rag/answer` | 同步执行检索 + 严格引用校验问答，返回 `VectorAnswerResponse` |
| `POST /v1/rag/answer/stream` | SSE 流式问答，依次推送 `evidences`、`delta` 与包含核验后引用的 `final` 事件 |

## Agent 能力封装（Vector Agent · Agno + 统一 PostgreSQL 记忆）

Vector Agent 位于 `src/vector_rag/agent/`，基于成熟的 **Agno 2.9** 异步运行时构建，不额外引入第二套数据库：

- **统一数据库与分层记忆**：通过 `AsyncPostgresDb` 直接复用主库 `vector_rag` 的异步连接池，在独立 Schema `vector_agent` 下维护 `vector_agent_sessions`（多轮会话历史）与 `vector_agent_memories`（Agno 自编辑长期用户记忆），按 `user_id` 强制隔离。
- **服务端身份绑定的 Vector 工具**：每次请求在服务端通过闭包绑定认证后的 `user_id`，向模型暴露 `vector_search_knowledge`（调用 Haystack RAG）、`vector_list_db_connections`、`vector_get_db_schema` 与 `vector_query_database`（走 `sqlglot` 只读 SQL 网关并写审计日志），模型无法伪造 `user_id` 或接触明文 DSN。
- **可控路由模式与引用核验**：支持 `auto`（自主路由）、`rag_first`（首轮确定性预检企业知识库防偷懒）、`sql_first`（预注入可用外部库与表名）；硬上限 `tool_call_limit=6`；最终答案同时校验 RAG 引用 `[ref:E#]` 与 SQL 引用 `[sql:Q#]`。
- **配套前端入口**：提供 `uv run vector-agent-os`（端口 `7777`），可直接接入官方 `agno-agi/agent-ui` 进行流式对话与工具步骤可视化演示。

| 路径 | 用法 |
| --- | --- |
| `GET /v1/agent/capabilities` | 查看 Vector Agent 引擎版本、PG Schema、模型与可用工具清单 |
| `POST /v1/agent/chat`、`POST /v1/agent/chat/stream` | 同步或 SSE 流式执行有状态 Agent 对话（推送 `step` / `evidences` / `delta` / `final`） |
| `GET /v1/agent/sessions`、`GET/DELETE .../sessions/{id}` | 查询与删除当前用户的持久化会话及历史消息 |
| `GET/POST /v1/agent/memories`、`DELETE .../memories/{id}` | 查询、手动写入与删除当前用户的跨会话长期记忆 |

## 数据中台与 RAG 交接

- 版本通常按 `pending → processing → published` 迁移。开启 `VRAG_EVALUATION_ENABLED` 并配置 `VRAG_EVALUATION_TOKEN` 后，写入完成的版本先进入 `evaluating`。评测服务通过带所有者凭据和 `X-Evaluation-Token` 的 `POST /v1/data/documents/{id}/versions/{version}/evaluation` 提交 `evaluation_id` 和 `passed`。通过时排入发布，驳回时保留原有活动版本并清理候选向量。
- Child 使用确定性 UUIDv5，按 `user_id`、`doc_id`、`version` 和从零开始的块位置生成。Parent 也有确定性 ID。
- Payload 字段为 `user_id`、`source_id`、`source_type`、`doc_id`、`version`、`is_active`、`status`、`parent_id`、`chunk_id`、`content`、`content_hash` 和 `locator`。定位字段为 `file_path`、`heading`、`page_number`、`line_start` 和 `line_end`，行号从 1 开始。
- Haystack 调用 [embeddings.py](../src/vector_rag/core/embeddings.py) 的 `EmbeddingClient.embed` 和 `SparseEncoder.query`。先在 Qdrant 按用户、`status=published`、`is_active=true` 过滤，再用 [visibility.py](../src/vector_rag/core/visibility.py) 的 `visible_chunk_ids` 核验 PG 中当前可见的 `doc_id/version/chunk_id`。
- 血缘 API 返回数据源、原件哈希、版本、清洗报告、父子块记录及 Qdrant 集合。数据库文档另带连接 ID、连接配置修订号、表和行身份哈希。

## API 入口

路径前缀为 `/v1/data`。失败响应包含 `code`、`message` 和 `request_id`。列表接口使用 `offset`、`limit` 分页，默认每页 50 项。数据源、文档、版本、外部连接列表加 `include_total=true` 后返回 `{"items": [...], "total": N}`。

| 路径 | 用法 |
| --- | --- |
| `/sources`、`/sources/{id}` | 创建、查看、重命名、删除数据源。创建时指定 `file`、`code` 或 `database` |
| `POST /sources/{id}/documents` | multipart 上传。字段为 `file`、可选相对 `path` 和可选 `deduplicate`。返回文档、版本和任务 ID |
| `/documents`、`/documents/{id}/versions` | 分页文档和版本。文档支持 `source_id`、`source_type`、`status`、`keyword` |
| `/documents/{id}/versions/{version}/cleaning-report`、`/lineage`、`/parents/{parent_id}` | 查看清洗、来源、块定位及授权父块 |
| `POST /documents/{id}/rebuild`、`DELETE /documents/{id}` | 使用最新已存原件生成新版本或软删除 |
| `/jobs/{id}`、`POST /jobs/{id}/retry` | 查询任务及重试临时或运行失败。门禁拒绝需提交修正后的文件 |
| `/db-connections`、`/db-connections/{id}` | 创建、读取、整体更新、删除连接。DSN 是只写字段 |
| `/db-connections/{id}/schema`、`POST .../probe` | 获取缓存 Schema 或重新探测。`?refresh=true` 强制刷新 |
| `POST /db-connections/{id}/sync`、`POST .../query` | 调度增量采集或在线执行只读 SELECT |
| `/dashboard/overview`、`/dashboard/jobs` | 查看个人数据资产、任务状态和失败率、清洗、Embedding 节省量及近 24 小时 SQL 查询统计 |

使用开发账号上传文件并批量导入本机目录。生产账号可以把 JWT 放在当前进程的 `VRAG_IMPORT_TOKEN` 环境变量中。

```powershell
$headers = @{ 'X-User-ID' = 'alice' }
$source = Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/data/sources -Method Post -Headers $headers -ContentType application/json -Body '{"name":"知识文档","kind":"file"}'
uv run vector-import .\my-docs $source.id --debug-user alice
```

外部连接创建示例，密码字段应通过客户端安全输入。

```json
{
  "name": "业务库",
  "dsn": "postgresql://reader:replace-me@db.example.com:5432/sales",
  "tables": [{"schema_name": "public", "table_name": "orders", "watermark": "updated_at"}]
}
```

创建 `database` 来源后，向同步端点提交 `source_id`、`schema_name` 和 `table_name`。同步使用主键和递增水位分页，允许同一水位有多行。更新行时由源系统推进水位。新连接默认按批索引，每批最多 200 行，单个批文档内按行生成父块，定位附带主键摘要。原有按行索引的来源继续使用原来的文档标识。需要用批量布局重新导入时可绑定新来源。

同步请求传入 `reconcile_deleted: true` 后，最后一页读取一份最多 20 万主键的只读快照。缺失行从相应的新批版本移除，空批进入墓碑清理。SQL 网关通过库权限、白名单和只读事务访问基础表，并将单次查询限制为 5 秒的源端语句超时、200 行及 4 MiB 响应数据。允许的 SQL 在审计表中以字面值占位的形式保存，被拒的输入记录摘要。

删除来源或连接时，数据库同步任务在同一个主库事务中取消。外部 Schema 探测和只读查询在主库事务结束后执行，结果返回前重新校验连接修订号。

私网来源通过 `VRAG_EXTERNAL_DB_CIDRS` 显式配置。生产连接使用 TLS 并校验证书，MySQL 使用经授权的解析后 IP，因此源证书需要包含该地址。建议为外部连接提供只读账号，并将授权限制在所需表上。

## 验证

运行 `uv run ruff check`、`uv run ruff format --check`、`uv run alembic check` 和 `uv run pytest`。集成测试复用现有服务，每个用例在 PostgreSQL 创建临时 schema 并使用独立用户 ID。测试结束后删除该 schema 和用例创建的 Qdrant 点。测试 PostgreSQL 账号需要创建 schema 的权限。

- `VRAG_TEST_DATABASE_URL` 和 `VRAG_TEST_QDRANT_URL` 启用实际 PostgreSQL 与 Qdrant 测试。
- `VRAG_TEST_POSTGRES_DSN` 和 `VRAG_TEST_MYSQL_DSN` 分别启用外部数据库测试。只在测试库中配置，测试会创建并删除临时命名的表。
- 测试注入兼容 OpenAI 的响应，并统计实际请求的块数。生产 Embedding 依赖部署时配置的真实服务。
