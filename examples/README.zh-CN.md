# Vector RAG 操作演示

[English](README.md) · 简体中文

按照[快速开始](../README.zh-CN.md#启动本地演示)启动服务。使用新注册的本地账户及本目录中的演示资源。数据库和 SAP 示例使用虚构数据。

| 步骤 | 操作 | 预期结果 |
| --- | --- | --- |
| 1. 账户 | 打开 `http://127.0.0.1:3080` 注册并登录。在账户安全中设置验证器或三道密保题，再用演示账户走一遍忘记密码流程。 | 成功进入工作台。恢复时先验证身份，再出现新密码页。 |
| 2. 对话 | 在设置 → 模型添加 OpenAI 兼容服务。地址填 `http://demo-model:18990/v1`，演示密钥填 `vector-demo-model`。测试连接并选择 `vector-demo-chat` 作为默认模型，再提一个简短问题。 | 连接测试列出模型，对话框收到流式回复。可替换为真实服务来演示回答质量。 |
| 3. 知识库 | 创建知识库，上传 [order-policy.md](fixtures/order-policy.md)，等索引发布。挂载知识库并询问 “What approval is required for SO-1042?”。 | 检索到 1,000 美元的规则，可查看原文和引用。 |
| 4. 数据库 | 添加 PostgreSQL 样例连接，选择 `public.orders`。探测表结构，启动同步，执行 `SELECT order_id, status, amount_usd FROM public.orders WHERE order_id = 'SO-1042'`。 | 返回一条订单，状态为 `awaiting_approval`，金额 1,200 美元。 |
| 5. Agent 与 Skill | 在 Vector Agent 绑定样例知识库和数据库，选内置 `sql-analytics` Skill。询问 “Look up SO-1042 in the database and find the approval policy.”。 | 查看所选资产、工具步骤和引用。额外 Skill 可参考 [order-review](skills/order-review/SKILL.md)。 |
| 6. SAP MCP | 新建一轮 Agent 对话并输入 `/mcp:sap-demo Look up SO-1042`。单独验证协议时使用下方脚本。 | `get_sales_order` 返回模拟状态和金额，示例仅可读取虚构数据。 |
| 7. Phoenix 看板 | 运行对话和检索后打开评测看板的追踪页，查看一条轨迹的 Span。在数据集和实验录入 SO-1042 的问题及参考答案，在评测器页选合适的评测器并运行实验。 | 能在轨迹中查看应用活动。评分需要可用评测器，模型评委还需要有效的模型凭据。 |
| 8. 评测助手 | 选择 Phoenix 项目和统一列表中的模型。用演示模型发送 “List Phoenix tools”，检查工具事件。使用自有模型时可针对当前项目使用轨迹分析建议。 | 演示模型调用 Phoenix 工具目录。联网能力取决于所选模型的传输层。 |
| 9. 外部连接 | 用有权限管理 Langfuse 配置的账户登录，在看板配置区域和项目凭据，保存并测试，然后开启新对话。 | 启用 [Langfuse 中继](../docs/environment.zh-CN.md#启用可选的-langfuse-导出)后，Langfuse 可查看耗时和计数，完整轨迹在 Phoenix 查看。 |

## 连接样例数据库

容器内地址为 `demo-orders:5432/vector_orders`，使用 [orders.sql](fixtures/orders.sql) 中的只读账户 `vector_example_read` 和样例密码。容器启动时将 TLS 证书写入 `backend/external-db-certs/demo-orders.crt`。生成的演示配置为 API 和 Worker 设置容器内的 `PGSSLROOTCERT`。早期演示配置可在 `backend/.env` 补设 `PGSSLROOTCERT=/etc/vector/external-db-certs/demo-orders.crt` 并重建 `demo-orders`。

在 `backend/.env` 的 `VRAG_EXTERNAL_DB_CIDRS` 中允许该 Compose 网络的 CIDR。用下方命令查询网络范围，填写配置后重建 API 和 Worker。

```sh
docker network inspect vector-rag_default --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'
docker compose --profile demo --profile app up -d --force-recreate api worker
```

用 `updated_at` 作为同步游标。如果 API 在宿主机运行，连接 `127.0.0.1:55433`，并将 `PGSSLROOTCERT` 设为宿主机上生成证书的绝对路径。

配置网络并启动服务后，在 `backend/` 运行：

```sh
uv run python ../examples/check_orders.py
```

脚本创建临时演示账户，查询 SO-1042 并等待同步完成，最后归档数据源并移除数据库连接。不同网关端口可传 `--url`，宿主机 API 可传 `--host 127.0.0.1:55433`。

## 直接验证 SAP 示例

```sh
cd backend
uv sync --locked
uv run python ../examples/check_sap_mcp.py
```

脚本打开真实 MCP 会话并调用只读模拟工具。要演示认证，在另一个终端设置临时的 `VECTOR_DEMO_SAP_TOKEN`，从 `backend/` 运行 `uv run python ../examples/sap_mcp.py`。检查脚本所在的终端也设置相同令牌。脚本验证无令牌时返回 HTTP 401，合法令牌可以调用。容器版 Agent 演示使用容器网络里的示例端点。生产接入需要经过授权的 SAP 集成和凭据。

## 试用 Agent 网页阅读

向 Agent 发送 “Read https://www.iana.org/help/example-domains”。DNS 将域名解析到允许访问的公网地址时，可在 `vector_fetch_webpage` 步骤查看 HTTP 状态和正文长度。

## 运行后端自动化演示

[后端演示](../backend/demo/README.md)可独立运行。它使用本地 PostgreSQL、Qdrant 和确定性模型，覆盖导入、同步、检索、Agent、评测及轨迹收集，并生成 Git 忽略的报告。

## 通过 Vector 执行 Phoenix 回归

在 Phoenix 创建数据集，每条样本包含 `input.question` 和 `output.expected_answer`。在 Vector API 和 Worker 配置 `VRAG_PHOENIX_API_URL`、`VRAG_PHOENIX_EVAL_DATASET_ID` 和 `VRAG_PHOENIX_EVAL_OWNER`。所有者应是已配置模型的测试账号的 Vector 用户 ID。修改后重启 API 和 Worker。

以下请求使用测试账号的 Vector Bearer 令牌：

1. 调用 `GET /v1/eval/phoenix/dataset`，复制 `version_id`。
2. 请求 `POST /v1/eval/runs`，请求体为 `{"engine":"phoenix","dataset_version_id":"<version_id>"}`。
3. 查询 `GET /v1/eval/runs/<eval_id>` 直到运行结束。
4. 在 Phoenix 打开对应数据集的实验。按 Vector 返回的 `phoenix.experiment_id` 找到实验，检查任务输出与 `passed` 和 `citation_accuracy` 评分。
