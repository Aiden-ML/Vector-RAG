# Vector RAG 操作演示

**简体中文** · [English](README.en.md)

先按首页[启动本地演示](../README.md#启动本地演示)拉起容器环境，注册一个本地演示账号，再结合本目录下的测试夹具依次验证以下核心链路（样例订单库与 SAP 服务均使用合成测试数据）：

| 步骤 | 操作说明 | 预期验证结果 |
| --- | --- | --- |
| 1. 账户与安全恢复 | 访问 `http://127.0.0.1:3080` 注册并登录；在 **设置 → 账户 → 安全** 中配置 TOTP 验证器或三道密保问题，随后退出演练一次「忘记密码」流程。 | 正常进入工作台；找回密码时须先通过身份校验，校验成功后才会展示新密码设置页。 |
| 2. 模型目录与流式对话 | 在 **设置 → 模型** 中添加 OpenAI 兼容服务（地址 `http://demo-model:18990/v1`，密钥 `vector-demo-model`），测试连通后将 `vector-demo-chat` 设为默认模型并发起一轮提问。 | 连通测试可列出内置模型，对话窗正常接收流式输出；如需验证真实推理质量可随时切换为自有模型服务。 |
| 3. 知识库与引用核验 | 新建知识库并上传 [`order-policy.md`](fixtures/order-policy.md)，等待版本状态变为已发布。在对话中挂载该知识库并提问 `What approval is required for SO-1042?`。 | 检索命中 1,000 美元财务审批阈值条款，回答附带可点开核对原文的内联引用标签。 |
| 4. 只读外部数据库 | 按下方说明接入样例 PostgreSQL，勾选白名单表 `public.orders`，探测表结构、触发一次增量同步，并执行 `SELECT order_id, status, amount_usd FROM public.orders WHERE order_id = 'SO-1042'`。 | 查询返回单条订单记录：状态为 `awaiting_approval`，金额为 `1200.00` 美元。 |
| 5. Agent 与 Skill 编排 | 在 Vector Agent 中同时绑定上述知识库与数据库连接，启用内置 `sql-analytics` Skill，提问 `Look up SO-1042 in the database and find the approval policy.`。 | 单轮对话内依次完成查库与检索，界面完整展示工具执行步骤、SQL 查询凭证与制度引用。自定义 Skill 模板可参考 [`order-review`](skills/order-review/SKILL.md)。 |
| 6. SAP MCP 按需调用 | 新开一轮对话输入 `/mcp:sap-demo Look up SO-1042`（如需单独验证底层 MCP 协议可运行下方脚本）。 | 外部工具 `get_sales_order` 返回模拟订单状态与金额，且仅对合成数据具备只读访问权限。 |
| 7. 轨迹追踪与实验看板 | 打开 **评测看板 → 追踪** 点开刚才那轮对话，逐级检查检索、工具与生成 Span；在「数据集与实验」中录入 `SO-1042` 问答样本并绑定评测器发起实验。 | 看板完整呈现应用调用瀑布图；配置有效评测器（模型裁判需有效模型凭据）后可产出量化评分。 |
| 8. 评测助手委托调用 | 在评测看板选中目标项目并在共享模型选择器中选定模型；使用演示模型发送 `List evaluation tools` 查看工具调用事件，或用自有模型辅助诊断项目异常轨迹。 | 演示模型成功调用评测服务内置工具目录；公网检索能力取决于所选模型自身传输层是否支持联网。 |
| 9. 外部监控指标中继 | 使用具备外部连接管理权限的账号登录，在评测看板填写外部监控区域与项目凭据，测试通过后新开一轮对话。 | 开启[外部指标导出](../docs/environment.md#启用外部指标导出)后，外部监控端收到运行耗时与调用计数，完整问答轨迹保留在内部评测看板。 |

## 连接样例数据库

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

1. 打开「评测看板 → 数据集与实验」。填写问题、参考答案与预期召回文件路径，再保存数据集。
2. 选择该数据集并发起评测。Vector Worker 会从固定样本执行实验，把评分和轨迹保存在 PostgreSQL。
3. 对同一 RAG 数据集分别关闭和启用图检索，在「实验对比」中核对 Recall@K、排序指标和 p95 延迟。
4. 自动化调用可使用鉴权接口 `POST /v1/eval/datasets`、`POST /v1/eval/datasets/{id}/runs` 和 `GET /v1/eval/runs/{eval_id}`。基准组传 `use_graph: false`，图检索组传 `use_graph: true`。
