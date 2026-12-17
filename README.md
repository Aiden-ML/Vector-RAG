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

**Vector RAG 是一个可自托管的问答工作台。** 你可以上传文档问规则，也可以接入只读数据库查记录。两种数据源可以单独使用。

| 业务问题 | 在工作台怎么查 | 如何核对 |
| --- | --- | --- |
| 操作手册改过几次，这次引用的是哪一版？ | 上传制度文件，等新版本发布后提问 | 从回答下方的「查看原文」打开引用版本，核对条款和适用范围 |
| 运营同事想知道某笔订单的状态，但手上的表格是昨天导出的 | 只授权订单表，让助手按订单号查询 | 按 SQL 引用核对来源（网关最多返回 200 行，统计总数应使用聚合），用相同条件的只读查询复查状态和金额 |

需要同时解释规则和记录时，助手可以在一轮里调用两种工具。是否查库、是否检索到有效条款，要看这一轮的执行记录。系统不替业务人员审批或发货。

## 在上游基础上做了什么

| 复用的能力 | Vector 增加的工作 | 代码入口 |
| --- | --- | --- |
| LibreChat 的会话界面和 Web 网关 | 关联项目、对话历史和多标签，接入账户模型目录，流式显示草稿与核验结果，按版本打开原件 | [会话适配](frontend/client/src/hooks/Chat/useVectorChat.ts) · [原件入口](frontend/client/src/components/Chat/VectorOriginal.tsx) |
| Haystack 流水线与 Qdrant 检索 | 后台建立新版本索引，按账户及活动版本过滤候选，再核对回答里的引用 | [检索管线](backend/src/vector_rag/rag/pipeline.py) · [版本管理](backend/src/vector_rag/api_catalog.py) |
| Agno 的工具调用循环、SQLGlot 的语法解析 | 将检索和查库封装为不同工具，对 SQL 再做表和函数白名单检查、只读执行及结果限制 | [工具接入](backend/src/vector_rag/agent/tools.py) · [SQL 网关](backend/src/vector_rag/sql_gateway.py) |
| Phoenix 的追踪、实验、评测器和助手 | 嵌入链路追踪、指标大盘、评测集与实验、评测器四个视图，向助手委托当前账户选中的模型，将请求耗时和步骤导出到项目 | [评测看板](frontend/client/src/components/EvalHub/) · [模型委托](backend/src/vector_rag/api_eval_assistant_model.py) |

检索与查库的执行路径、数据存储位置和可选组件见[技术架构](backend/docs/ARCHITECTURE.md)。上游版本和许可见[第三方说明](docs/third-party.md)。

## 启动本地演示

需安装 Python 3.12 及 Docker Compose v2.24+。在全新克隆的仓库目录中执行：

```sh
git clone https://github.com/Aiden-ML/Vector-RAG.git
cd Vector-RAG
python examples/configure.py
docker compose --profile demo --profile app up --build -d
```

`examples/configure.py` 会生成本地演示所需的环境文件。若当前目录已存在 `.env` 文件，脚本会直接退出以避免覆盖现有配置；请在全新目录试跑演示，或参考[安装与环境配置](docs/environment.md)调整现有实例。

服务就绪后访问 [`http://127.0.0.1:3080`](http://127.0.0.1:3080) 注册并登录。在 **设置 → 模型** 中添加内置演示模型，测试连接后设为默认：

| 配置项 | 演示值 |
| --- | --- |
| 服务类型 | OpenAI 兼容 |
| 服务地址 | `http://demo-model:18990/v1` |
| API 密钥 | `vector-demo-model` |
| 模型 ID | `vector-demo-chat` |

演示使用合成订单与确定性模型桩，适合检查服务是否连通。要判断模型能否理解自己的问题，请接入实际使用的模型，并核对哪些文档片段、查询结果和追踪内容允许发往外部服务。

## 用一笔订单走完主链路

**文档问答。** 在「资产管理」新建知识库，上传 [审批制度](examples/fixtures/order-policy.md)。发布后提问`Find the finance approval policy in the knowledge base.`。核对原文里的 *over USD 1,000*。金额恰好为 1,000 美元时，不能据此认定超过门槛。

**数据库问答。** 按[连接样例数据库](examples/README.md#连接样例数据库)授权 `public.orders`，询问`Look up SO-1042 in the database.`。样例记录为 1,200 美元、`awaiting_approval`。可直接运行[只读核对脚本](examples/check_orders.py)中的查询。查当前状态无需先把整张表同步到知识库。

**检查回答。** 在「评测看板 → 链路追踪」选择 `vector-rag`，检查本次实际调用了哪些工具。要比较两个配置，请用同一批问题核对结果、失败样本和成本，见[验证说明](tests/system/README.md)。

当前有本地功能验证，尚无可公开核验的生产并发、客户反馈或业务问答准确率。公开检索集上的命中率不能回答这些问题。

## 文档与目录导航

| 目标场景 | 入口文档 |
| --- | --- |
| 生产环境独立部署或宿主机源码启动 | [安装与环境配置](docs/environment.md) |
| 配置模型、挂载数据源或排查单次回答 | [使用指南](docs/user-guide.md) |
| 了解存储模型、核心流水线与后端 HTTP 接口 | [后端技术架构](backend/docs/ARCHITECTURE.md) |
| 日常巡检、数据卷备份与版本发布流程 | [维护与发布](docs/maintenance.md) |
| 执行单元、集成、系统与 Compose 交付验收测试 | [测试目录](tests/README.md) |
| 查看功能、验证范围与外部集成边界 | [功能与验证范围](docs/release-notes.md) |

仓库顶层目录划分：[`frontend/`](frontend/) 为 Web 工作台与接入网关；[`backend/`](backend/) 包含 Vector API、后台 Worker、数据接入、混合检索、Agent 运行时与评测服务；[`examples/`](examples/) 提供一键演示配置与测试夹具；[`tests/`](tests/) 汇总分层测试与生产 Compose 验收脚本。

[贡献指南](CONTRIBUTING.md#参与贡献) · [行为准则](CODE_OF_CONDUCT.md#行为准则) · [安全政策](SECURITY.md#安全政策) · [获取帮助](SUPPORT.md#获取帮助) · [更新记录](CHANGELOG.md#更新记录)

Vector RAG 自有代码基于 [MIT 许可证](LICENSE) 开源；内嵌组件与随包字体的授权条款见[第三方许可说明](docs/third-party.md)。
