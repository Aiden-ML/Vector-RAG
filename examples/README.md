# Vector RAG 操作演示

**简体中文** · [English](README.en.md)

先按首页[启动本地演示](../README.md#启动本地演示)拉起容器环境，注册一个本地演示账号，再结合本目录下的测试夹具依次验证以下核心链路（样例订单库与 SAP 服务均使用合成测试数据）：

| 步骤 | 操作说明 | 预期验证结果 |
| --- | --- | --- |
| 1. 账户与安全恢复 | 访问 `http://127.0.0.1:3080` 注册并登录；在 **设置 → 账户 → 安全** 中配置 TOTP 验证器或三道密保问题，随后退出演练一次「忘记密码」流程。 | 正常进入工作台；找回密码时须先通过身份校验，校验成功后才会展示新密码设置页。 |
| 2. 模型目录与流式对话 | 在 **设置 → 模型** 中添加 OpenAI 兼容服务（地址 `http://demo-model:18990/v1`，密钥 `vector-demo-model`），测试连通后将 `vector-demo-chat` 设为默认模型并发起一轮提问。 | 连通测试可列出内置模型，对话窗正常接收流式输出；如需验证真实推理质量可随时切换为自有模型服务。 |
| 说明 | [演示模型](../backend/demo/demo_model_gateway.py)按关键词触发工具，并使用固定回复。第 3、4 步分别挂载一种来源，关闭 SAP。 | 核对实际工具结果。测试自然语言理解、流式生成和答案质量时换用真实模型。 |
| 3. 知识库 | 上传并发布 [审批制度](fixtures/order-policy.md)，挂载知识库，发送 `Find the finance approval policy in the knowledge base.` | 检查检索结果是否包含超过 1,000 美元的条款。有有效引用时，从回答下方打开原文。 |
| 4. 只读查询 | 按下文连接样例库，仅授权 `public.orders`，发送 `Look up SO-1042 in the database.` | 对照下方 SQL 检查金额 1200.00 美元和状态 `awaiting_approval`。在线查询无需同步。 |
| 5. 可选跨源检查 | 用真实模型挂载两种来源，询问这笔订单是否超过审批门槛。参考 [Skill](skills/order-review/SKILL.md)。 | 分别核对金额和制度。任一证据缺失时，记录为未验证。 |
| 6. SAP MCP 按需调用 | 新开一轮对话输入 `/mcp:sap-demo Look up SO-1042`（如需单独验证底层 MCP 协议可运行下方脚本）。 | 外部工具 `get_sales_order` 返回模拟订单状态与金额，且仅对合成数据具备只读访问权限。 |
| 7. 链路追踪 | 在评测看板选择 `vector-rag` 项目，按时间定位请求。 | 核对实际步骤与错误。评测器需另查绑定对象与逐条得分。 |
| 8. 评测助手 | 在看板展开助手，选模型后发送问题，再次点击助手按钮。 | 检查能否收到回复和收起侧栏。 |
| 9. 可选监控 | 管理员在设置中配置 Langfuse，按[环境说明](../docs/environment.md)启用中继。 | 检查新请求的耗时与调用计数。 |

## 连接样例数据库

```sql
SELECT order_id, status, amount_usd FROM public.orders WHERE order_id = 'SO-1042';
```

容器网络内的样例库地址为 `demo-orders:5432/vector_orders`，只读账号为 `vector_example_read`（密码见 [`orders.sql`](fixtures/orders.sql)）。`demo-orders` 容器启动时会将自签名 TLS 证书输出至 `backend/external-db-certs/demo-orders.crt`，`examples/configure.py` 生成的配置会自动为 API 与 Worker 容器注入 `PGSSLROOTCERT`。若使用的是早期生成的环境文件，可在 `backend/.env` 中补加 `PGSSLROOTCERT=/etc/vector/external-db-certs/demo-orders.crt` 并重建 `demo-orders` 容器。

接入前需在 `backend/.env` 的 `VRAG_EXTERNAL_DB_CIDRS` 中放行当前 Compose 网络子网，查询子网并重建 API 与 Worker：

```sh
docker network inspect vector-rag_default --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'
docker compose --profile demo --profile app up -d --force-recreate api worker
```

配置增量同步时以 `updated_at` 作为水位游标。若 Vector API 直接在宿主机运行，请连接回环映射端口 `127.0.0.1:55433`，并将宿主机环境变量 `PGSSLROOTCERT` 指向生成证书的本地绝对路径。

服务就绪后，可在 `backend/` 下运行自动化核验脚本：

```sh
uv run python ../examples/check_orders.py
```

该脚本会注册临时演示账号，在线查询 `SO-1042` 并等待增量同步任务完成，验证通过后自动归档数据源并清理数据库连接（可通过 `--url` 指定自定义网关端口，宿主机运行 API 时可附加 `--host 127.0.0.1:55433`）。

## 直接验证 SAP 示例

```sh
cd backend
uv sync --locked
uv run python ../examples/check_sap_mcp.py
```

脚本会建立真实的 MCP 客户端会话并调用只读模拟工具。如需验证 Bearer 鉴权拦截：在一个终端设置临时环境变量 `VECTOR_DEMO_SAP_TOKEN` 并从 `backend/` 启动 `uv run python ../examples/sap_mcp.py`，在另一个终端设置相同令牌后运行 `check_sap_mcp.py`，脚本会依次验证无令牌请求返回 HTTP 401、携带合法令牌可正常完成工具调用。生产环境请替换为经企业授权的真实 SAP 集成服务与凭据。

## 试用 Agent 网页阅读

在 Agent 对话窗发送 `Read https://www.iana.org/help/example-domains`。当运行环境的 DNS 能将该域名解析至公网地址且具备 HTTPS 出网访问时，可在 `vector_fetch_webpage` 工具步骤中查看返回的 HTTP 状态码与提取正文长度。

## 运行后端自动化演示

[`backend/demo/`](../backend/demo/README.md) 提供不依赖前端界面的独立多进程后端验收脚本，基于本地 PostgreSQL、Qdrant 与确定性模型桩一次性跑通文档入库、外库同步、混合检索、Agent 多模式编排与评测轨迹采集，并在本地输出受 Git 忽略的 JSON 验收报告。

## 通过 Vector 执行回归评测

Phoenix 页面中的数据集和实验由 Phoenix 管理。以下流程使用 Vector 鉴权接口，不能直接套用 Phoenix 数据集 ID。
1. 用 `POST /v1/eval/datasets` 保存问题与参考答案快照。
2. 用 `POST /v1/eval/datasets/{dataset_id}/runs` 提交任务，确认 Worker 在运行。
3. 用 `GET /v1/eval/runs/{eval_id}` 查看结果。保持样本和语料版本一致，逐题核对新增错误和改善。
