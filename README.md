<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/vector-rag-icon-dark.svg">
    <img src="docs/assets/vector-rag-icon.svg" width="84" height="84" alt="">
  </picture>
</p>

<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/vector-rag-wordmark-dark.svg">
    <img src="docs/assets/vector-rag-wordmark.svg" width="430" alt="Vector RAG">
  </picture>
</h1>

<p align="center"><strong>简体中文</strong> · <a href="README.en.md">English</a></p>

Vector RAG 是一个自托管 AI 工作台，适合回答需要同时查业务数据和文档的问题。比如，问一笔订单能不能发货，Agent 可以先到只读数据库查订单状态，再从知识库查审批规则，并把回答所用的依据展示出来。

同一条链路也能用来做评测。打开一条运行轨迹，可以查看耗时和工具步骤。替换模型、调整检索或修改 Agent 后，可以用固定版本的数据集重跑并检查结果。

## 启动本地演示

安装 Python 3.12 和 Docker Compose v2.24 或更新版本。从新克隆的目录启动：

```sh
git clone https://github.com/Aiden-ML/Vector-RAG.git
cd Vector-RAG
python examples/configure.py
docker compose --profile demo --profile app up --build -d
```

配置脚本会生成本地演示配置。如果目录里已有环境文件，用新克隆的目录试跑，或按[安装文档](docs/environment.zh-CN.md)配置现有部署。

打开[本机 3080 端口](http://127.0.0.1:3080)，注册并登录。在**设置 → 模型**中添加下表的演示模型，测试连接后设为默认。

| 模型设置 | 演示值 |
| --- | --- |
| 服务类型 | OpenAI 兼容 |
| 服务地址 | `http://demo-model:18990/v1` |
| API 密钥 | `vector-demo-model` |
| 模型 ID | `vector-demo-chat` |

演示用虚构业务数据和按脚本响应的模型服务，直接体验流程无需付费模型账户。要评估真实输入上的回答质量，再配置自己的模型。

## 用一笔订单走完主链路

1. **先查规则。** 从左栏打开**资产管理**，创建知识库并上传[样例订单审批规则](examples/fixtures/order-policy.md)，等文档发布。在对话中挂载知识库，输入 `What does the approval policy say about SO-1042?`，再点开引用核对原文。
2. **再查订单。** 按[样例数据库说明](examples/README.zh-CN.md#连接样例数据库)完成接入，输入 `Look up SO-1042 in the database and find the approval policy.` 数据库里这笔订单金额为 1,200 美元，状态为待审批。规则文档规定超过 1,000 美元需要财务审批。可以分别核对查询结果和文档引用。
3. **回看这次回答。** 在**评测看板**打开对应轨迹，查看检索到了什么、执行了哪些工具、各步骤花了多长时间。要重复验证，把问题和参考答案加入评测看板的数据集，按[回归评测步骤](examples/README.zh-CN.md#通过-vector-执行回归评测)运行。

[完整演示](examples/README.zh-CN.md)还包括账号恢复、只读 SAP MCP 示例和评测助手。

## 请求在系统里怎么走

```mermaid
flowchart LR
    Browser["浏览器"] --> Web["网页网关"]
    Web --> API["Vector API"]
    API --> Agent["Agent"]
    Agent --> Retrieval["知识库检索"]
    Agent --> Tools["只读 SQL 与 MCP"]
    Upload["文档导入与数据库同步"] --> Jobs["PostgreSQL 任务队列"]
    Jobs --> Worker["后台 Worker"]
    Worker --> Index["Qdrant 索引"]
    Retrieval --> Index
    Retrieval --> Visibility["PostgreSQL 版本与权限核验"]
    Agent --> Traces["运行轨迹"]
    API --> Jobs
    Worker --> Experiments["回归实验"]
```

**数据中台。** 文档由后台 Worker 处理，发布后才可检索。Qdrant 找出候选段落，PostgreSQL 再核对它是否属于当前用户可看的已发布版本。查询外部业务库时，Vector 通过只读 SQL 网关执行。

**Agent。** 一轮对话可以同时使用检索片段、SQL 查询结果和已启用的 MCP 工具。Skill 可以指导 Agent 如何使用这些能力。主对话和评测助手共用该账户配置的模型列表。

**评测中台。** Vector 固定评测集版本，把任务交给 Worker 执行自己的 Agent，再按样本记录结果和评分。部署时也可以把选定的运行指标导出到外部服务。

## 接下来读什么

| 要做的事 | 文档 |
| --- | --- |
| 配置实际部署或在宿主机从源码运行 | [安装与环境配置](docs/environment.zh-CN.md) |
| 配置模型、挂载数据或排查一条回答 | [使用指南](docs/user-guide.zh-CN.md) |
| 阅读实现和 API 入口 | [架构文档](backend/docs/ARCHITECTURE.md) |
| 检查服务、备份数据或发布新版本 | [维护与发布](docs/maintenance.zh-CN.md) |
| 运行单元、集成、系统与交付检查 | [测试目录](tests/README.zh-CN.md) |
| 查看预发布内容与外部服务验证范围 | [发布说明](docs/release-notes.zh-CN.md) |

[frontend](frontend/) 是网页应用和网关。[backend](backend/) 包含 Vector API、Worker、数据处理、检索、Agent 和评测。[examples](examples/) 提供演示配置和样例数据，[tests](tests/) 提供各层测试的运行入口。

[贡献指南](CONTRIBUTING.md#参与贡献) · [行为准则](CODE_OF_CONDUCT.md#行为准则) · [安全政策](SECURITY.md#安全政策) · [获取帮助](SUPPORT.md#获取帮助) · [更新记录](CHANGELOG.md#中文更新记录)

Vector RAG 自有代码采用 [MIT 许可证](LICENSE)。组件和字体的许可见[第三方许可说明](docs/third-party.zh-CN.md)。
