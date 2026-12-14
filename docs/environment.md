# 安装与环境配置

**简体中文** · [English](environment.en.md)

## 环境要求

- **容器化部署**：Docker Engine 与 Docker Compose v2.24 及以上版本。
- **配置脚本与后端测试**：Python 3.12。
- **前端源码构建**：Node.js 24 与 npm（具体包管理器版本见 `frontend/package.json`）。

快速体验可在全新检出的目录中直接执行[启动本地演示](../README.md#启动本地演示)。Compose 的 `app` profile 会拉起 Web 网关、MongoDB、Vector API、后台 Worker、PostgreSQL 和 Qdrant。评测在 Vector API 和 Worker 内运行。Web 网关和 Vector API 默认绑定本机回环地址上的 `3080` 与 `8000`。

## 配置独立部署

1. 分别参照各自目录下的 `.env.example` 创建 `frontend/.env` 与 `backend/.env`。
2. 配置独立的会话签名密钥与凭据加密密钥：
   - 在仓库根目录 `.env` 中设置 `VRAG_JWT_SECRET`，Compose 会将该密钥同时注入 Web 网关与 Vector API。
   - 使用以下命令生成独立的 Fernet 密钥并填入 `backend/.env` 的 `VRAG_FERNET_KEY`（服务重启或升级时必须保持该密钥不变，否则无法解密已入库的外部连接与模型凭据）：

   ```sh
   python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
   ```

3. 在 `backend/.env` 中配置 1024 维 Embedding 服务的 `VRAG_EMBEDDING_BASE_URL`、`VRAG_EMBEDDING_API_KEY` 与 `VRAG_EMBEDDING_MODEL`。登录工作台后可在 **设置 → 模型** 中配置对话模型；如需直接调用独立的 `/v1/rag/answer` 接口、检索改写或批量评测裁判模型，建议同步在 `backend/.env` 中配置 `VRAG_LLM_*`。
4. 在 `backend/.env` 中设置 `VRAG_ENVIRONMENT=production` 与 `VRAG_ALLOW_DEBUG_HEADER=false`。
5. 若修改了默认 PostgreSQL 密码，需在根目录 `.env` 中同步设置 `VRAG_POSTGRES_PASSWORD` 与 `VRAG_CONTAINER_DATABASE_URL`（连接 URL 中的特殊字符须做 URL 编码）。
6. 启动服务栈：`docker compose --profile app up --build -d`。

通过反向代理对外暴露服务时，将 `VECTOR_PUBLIC_URL` 设为公网 HTTPS 源地址，由同一网关转发网页与 API，数据库和向量库端口保持内网访问。外部业务库与网页抓取工具的访问网段应按实际需求通过白名单收敛。服务巡检与数据卷备份详见[维护与发布](maintenance.md)。

## 从源码运行

1. **启动基础设施**：在本机回环地址启动 PostgreSQL 16、Qdrant 1.16.3 与 MongoDB，创建空的 `vector_rag` 数据库及具备建表与建 Schema 权限的数据库账号。在 `backend/.env` 中将 `VRAG_DATABASE_URL` 与 `VRAG_QDRANT_URL` 指向本机实例，并填妥 `VRAG_JWT_SECRET`、`VRAG_FERNET_KEY` 与 `VRAG_EMBEDDING_*`。
2. **安装后端并执行迁移**（在 `backend/` 目录下）：

   ```sh
   uv sync --locked
   uv run alembic upgrade head
   ```

3. **启动 API 与 Worker**：开启两个终端，在 `backend/` 下分别执行 `uv run vector-api` 与 `uv run vector-worker`（共用同一份 `backend/.env`）。
4. **构建并启动 Web 网关**：在 `frontend/.env` 中配置本机 `MONGO_URI`、`VECTOR_API_URL`、与后端一致的 `VRAG_JWT_SECRET` 以及下表所列的 Web 密钥，然后在 `frontend/` 下执行：

   ```sh
   npm ci
   npm run frontend
   npm run backend
   ```

网关默认监听 `3080` 端口并直接托管前端生产构建产物。启动后可参照[宿主机浏览器验收](../tests/delivery/README.md#宿主机浏览器验收)执行端到端核验。

## 在本机启用 BGE-M3 混合检索

在 `backend` 目录运行 `uv sync --extra bge-m3`。把 `VRAG_BGE_M3_MODEL_PATH` 设为包含 `model.onnx`、`model.onnx.data` 和 `tokenizer.json` 的目录。API 和 Worker 使用同一份导出的权重。只读取 dense_vecs，稀疏检索统一使用 BM25。原 vector_chunks_m3 集合需迁移到 vector_chunks_m3_bm25。

已有知识库时，先停止两个旧进程，用上述配置在 `backend` 运行 `uv run --extra bge-m3 vector-migrate-index`，迁移完成后再启动 API 和 Worker。迁移从已索引切片的文本生成新向量并保留原集合。切换之后的新写入只进入新集合。需要原有图实体的语义向量时，重新发布相关文档生成当前模型的实体向量。

将 `VRAG_RERANK_BASE_URL` 和 `VRAG_RERANK_API_KEY` 指向实际运行的精排端点，默认请求本地轻量 `Qwen/Qwen3-Reranker-0.6B`（普通设备零压力运行）。客户端自动兼容 OpenAI/Jina `/rerank` 协议与阿里云百炼 DashScope 原生 `/text-rerank` 协议（如 `qwen3.7-text-rerank`）。登录工作台后，也可在 **设置 → 模型 → Reranker** 中按账户可视化配置外部云端重排 API、探测可用 Rerank 模型列表、测试连通并热切换，随时一键恢复本地默认。调用搜索时开启 `use_rerank`。每个 API 进程默认只并发一次精排，`VRAG_RERANK_CONCURRENCY` 允许设为 1 或 2。事实模型支持通用中英文三分类 NLI 模型（如 `mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`）及 Longformer 检查点，按进程串行推理。

需要按整组检索结果拒答时，将 `VRAG_RERANK_ABSTENTION_THRESHOLD` 设为有限数值。仅在请求启用精排时生效，默认关闭。最高精排分低于阈值会返回空证据和 `below_rerank_threshold`，等于阈值时放行。精排不可用时返回 HTTP 503。请求参数 `min_score` 仍用于逐条过滤。

用独立标注集校准。若允许在 100 道有证据的校准题中误拒最多 5 道，将每题最高精排分从低到高排列，取第 6 个值。固定阈值后，在留出的题目中分别检查误拒率和证据不足拦截率。语料、模型或分数归一化方式变化后需要重新校准。高相关性本身无法证明证据充足。

## 启用文档自动建图

在 `backend/.env` 配置支持 JSON 模式的 `VRAG_LLM_*` 模型，设置 `VRAG_GRAPH_EXTRACTION_ENABLED=true` 并重启 Worker。处理新文档版本时，Worker 会把切片提交给该模型，校验关系引用的原文，将关系与文档版本和切片一起存入 PostgreSQL。用 `hybrid_graph` 模式检索即可使用已发布的关系。已发布的旧版本需要重新导入为新版本才会执行抽取。部分抽取失败时，文本索引仍可发布，失败批次计入清洗报告。

在同一知识库上传同路径的新内容会创建新版本。新版本发布后，检索只使用新版的切片和关系，旧版本仍可用于查看历史。删除文档或知识库后，检索立即隐藏相关证据，后台清理任务随后移除向量和关系边。

知识库的 `config.graph_ontology.relations` 可以为每个谓词指定 `subject_type` 和 `object_type`。Worker 按这些约束抽取，保存关系方向、原文引句及正文中可核验的条件。Qdrant 在同一实例中用单独集合索引实体名称和别名。设置 `VRAG_GRAPH_QUERY_GROUNDING_ENABLED=true` 后，缺少明确标识或别名的查询会先提取概念，再匹配语义起点。

用 `POST /v1/rag/search` 的 `mode: "graph"` 单测图路径。可通过 `graph_options` 传入 `seed_types`、`predicates_by_hop` 和遍历 `direction`。混合模式下 `candidate_k` 保留给文本候选，`graph_candidate_k` 控制额外加入的图候选。

## 启用外部指标导出

每个部署实例可接入一个外部指标接收端：
- **宿主机源码运行**：在 `backend/.env` 中设置 `VRAG_LANGFUSE_RELAY_ENDPOINT=http://127.0.0.1:3080/internal/vector/langfuse/v1/traces`。
- **Compose 容器运行**：在根目录 `.env` 中设置 `VRAG_CONTAINER_LANGFUSE_RELAY_ENDPOINT=http://web:3080/internal/vector/langfuse/v1/traces`（`examples/configure.py` 会自动写入该容器内网地址）。

更新配置后重启 API 与 Worker，使用具备外部连接管理权限的管理员账号登录，在评测看板保存项目密钥并启用连接。网关会通过 OpenTelemetry 将运行耗时、状态与调用计数转发至外部平台（不含用户提问与回答正文）；完整调用轨迹仍保存在内部评测服务中。该中继依赖网关与后端共享的 `VRAG_JWT_SECRET`，按多租户独立路由的部署会自动跳过该中继。

## 核心环境变量速查

| 变量名 | 作用域与用途 |
| --- | --- |
| `JWT_SECRET`、`JWT_REFRESH_SECRET` | Web 登录态与刷新令牌签名密钥（`frontend/.env`） |
| `CREDS_KEY`、`CREDS_IV` | Web 网关凭据对称加密密钥与初始化向量（`frontend/.env`） |
| `VRAG_JWT_SECRET` | Web 网关与 Vector API 共享的 HS256 签名密钥 |
| `VRAG_FERNET_KEY` | Vector 后端加密外部数据库 DSN 与用户模型 API Key 的 Fernet 密钥 |
| `VRAG_EMBEDDING_BASE_URL`、`VRAG_EMBEDDING_API_KEY`、`VRAG_EMBEDDING_MODEL` | OpenAI 兼容的 1024 维向量嵌入服务配置 |
| `VRAG_RERANK_BASE_URL`、`VRAG_RERANK_API_KEY`、`VRAG_RERANK_MODEL` | 服务端默认精排配置（默认 `Qwen/Qwen3-Reranker-0.6B`，兼容 OpenAI/Jina 与百炼 DashScope 协议） |
| `VRAG_RERANK_ABSTENTION_THRESHOLD` | 第一道精排拒答阈值；Top-1 精排分低于该值时直接拒答（在 FEVER + 0.6B 上校准安全区为 `0.35~0.50`，推荐 `0.45`） |
| `VRAG_FACT_MODEL_PATH`、`VRAG_FACT_MODEL_DEVICE` | 本地事实核验模型目录与推理设备（支持通用中英文三分类 NLI 模型及 Longformer 检查点） |
| `VRAG_EXTERNAL_DB_CIDRS`、`VRAG_WEB_ALLOWED_CIDRS` | 显式放行的外部业务数据库私网段与网页抓取目标网段 |

所有密钥仅应存放在受 `.gitignore` 忽略的本地环境文件或生产密钥管理服务（KMS / Secret Manager）中。`examples/configure.py` 检测到已有环境文件时会拒绝覆盖并退出。

## 在精排后启用本地事实核验

在 `backend` 中运行 `uv sync --locked --extra fact-verifier`；若同时启用本地嵌入，可追加 `--extra bge-m3`。模型来源与许可说明见[第三方说明](third-party.md)。

`VRAG_FACT_MODEL_PATH` 支持两种本地模型形态，进程启动时通过目录内的 `config.json` 自动识别：

- **通用中英文三分类 NLI 模型（推荐用于企业文档）**：直接准备包含 `config.json`、`tokenizer.json` 与 `model.safetensors` 的本地模型目录（例如 `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`），无需额外转换脚本。推理时会先对整段证据做三分类与 `0.50` 置信度底线过滤，仅对非拒答文档继续逐句打分抽取关键原句。
- **Longformer 联合分类检查点**：若使用 MultiVerS 等完整训练检查点，可先执行转换脚本导出安全张量目录：

```sh
uv run --extra fact-verifier python scripts/prepare_fact_model.py /models/claims.ckpt /models/encoder /models/fact-verifier
```

设置 `VRAG_FACT_MODEL_PATH=/models/fact-verifier` 并重启 API 即可生效。默认运行在 CPU 上，具备兼容 GPU 环境时可设置 `VRAG_FACT_MODEL_DEVICE=cuda`。模型按进程首次请求时懒加载，运行期不访问外部仓库；移除该变量并重启即可退回原流程。

在 `backend/` 下本机启动时，可把核验模型路径单独放在 `.env.fact-verifier`。主配置 `.env` 和进程环境变量优先。默认演示镜像未包含可选模型依赖和权重。通过 `/v1/rag/capabilities` 查看模型配置，并在实际检索轨迹中检查 `rerank_applied`。

`verify_claim` 接收陈述句。系统逐篇核验最多十条可见片段，选择置信度最高的非中性来源，只把分数至少为 0.5 的证据句交给回答模型确认。没有证据、来源方向冲突或模型意见不一致时拒答。超过单篇 4096 个词元时返回输入错误，模型不可用时返回服务错误。

开放问答先使用当前语言模型从可见资料提出最多三条待核论断，最终返回模型选中的原文和引用。Agent 只从知识库工具接收筛选后的证据，并在发布前核对回答。启用前请先验证目标语言与业务数据，科学文献上的结果不能代表中文业务问答。
