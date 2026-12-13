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

Vector RAG 是一个面向私有化部署的 Agentic RAG 工作台，用于处理需要同时结合**实时业务库数据**与**制度、规范、代码等文档**的问答场景。以订单发运核验为例：Agent 先通过只读 SQL 网关查询订单当前状态与金额，再从已发布知识库中检索对应的审批规则，并在回答中附上可核对的查询凭证与原文引用。

线上对话与离线评测共用同一条执行链路。单次回答可在追踪视图中下钻查看检索命中、工具执行与各阶段耗时；切换模型、调整检索参数或修改 Agent 策略后，可锁定数据集版本发起回归实验，逐样本对比输出变化与引用准确率。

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

演示环境使用模拟业务数据与确定性桩模型，无需配置付费模型账号即可跑通全流程；如需评估真实语料上的生成效果，可在模型设置中接入自有模型服务。

## 用一笔订单走完主链路

1. **导入制度文档并核验引用。** 在左栏打开 **资产管理**，新建知识库并上传样例文档 [`order-policy.md`](examples/fixtures/order-policy.md)。待文档状态变为已发布后，在会话中挂载该知识库并提问 `What does the approval policy say about SO-1042?`，点开回答中的引用标签核对命中段落。
2. **联合查询实时订单与审批规则。** 按[连接样例数据库](examples/README.md#连接样例数据库)接入业务库，提问 `Look up SO-1042 in the database and find the approval policy.` 样例库中 `SO-1042` 金额为 1,200 美元、状态为 `awaiting_approval`，制度规定超过 1,000 美元的订单须经财务审批。可在界面中分别核对 SQL 返回行与制度原文引用。
3. **下钻运行轨迹并发起回归。** 打开 **评测看板** 找到刚才那轮对话的 Trace，逐层检查检索结果、工具调用参数及各阶段耗时。需要做版本回归时，将该问题与参考答案写入评测集，按[回归评测流程](examples/README.md#通过-vector-执行回归评测)重跑比对。

进阶场景（密保/验证器账号恢复、只读 SAP MCP 服务接入与评测助手）见[完整操作演示](examples/README.md)。

## 架构与数据流

```mermaid
flowchart LR
    Browser["浏览器"] --> Web["Web 网关"]
    Web --> API["Vector API"]
    API --> Agent["Vector Agent"]
    Agent --> Retrieval["混合检索与引用核验"]
    Agent --> Tools["只读 SQL 网关与 MCP"]
    Upload["文档上传与外库同步"] --> Jobs["PostgreSQL 任务队列"]
    Jobs --> Worker["后台 Worker"]
    Worker --> Index["Qdrant 向量索引"]
    Retrieval --> Index
    Retrieval --> Visibility["PostgreSQL 版本与权限核验"]
    Agent --> Traces["运行轨迹 (OTLP / PG)"]
    API --> Jobs
    Worker --> Experiments["数据集回归实验"]
```

- **数据中台与混合检索**：文档与外部库同步均由后台 Worker 异步处理，完成构建并发布后才对外可见。检索阶段由 Qdrant 执行稠密向量与 BM25 稀疏向量的混合召回，再回查 PostgreSQL 校验当前用户权限与活动已发布版本，避免版本切换或软删除窗口期的脏读；在线业务库查询统一经由 AST 级只读 SQL 网关执行。
- **Agent 运行时**：单轮对话可组合知识库检索、只读 SQL 查询、沙箱工作区与按需开启的外部 MCP 工具，并通过 `SKILL.md` 规程约束操作步骤，支持四档工具权限控制与人工审批恢复（HITL）。主对话与评测助手共享账户级模型目录。
- **评测与可观测性**：自动采集检索、重排、工具调用、生成与引用核验各阶段的父子 Span。回归评测通过锁定数据集版本，交由 Worker 驱动真实 Agent 链路批量执行并记录逐题得分，同时支持将脱敏运行指标中继导出至外部监控平台。

## 检索与事实核验实测

在 SciFact 开发集的 300 条英文论断上，BGE-M3 与 BM25 混合检索的 Recall@50 为 **93.20%**。经 Qwen3-Reranker-0.6B 精排，Recall@10 为 **90.13%**，MRR@10 为 **0.7420**。本地事实模型独立判对 293 条，回答模型复核后最终判对 283 条，三分类准确率 **94.33%**。其中 111 条在本地判定证据不足，跳过生成。

这组数据衡量英文论断核验，开放问答和中文业务场景需单独评估。[查看测试条件、逐题记录和复算命令](tests/system/README.md#scifact-检索与事实核验)。

## 文档与目录导航

| 目标场景 | 入口文档 |
| --- | --- |
| 生产环境独立部署或宿主机源码启动 | [安装与环境配置](docs/environment.md) |
| 配置模型、挂载数据源或排查单次回答 | [使用指南](docs/user-guide.md) |
| 了解存储模型、核心流水线与后端 HTTP 接口 | [后端技术架构](backend/docs/ARCHITECTURE.md) |
| 日常巡检、数据卷备份与版本发布流程 | [维护与发布](docs/maintenance.md) |
| 执行单元、集成、系统与 Compose 交付验收测试 | [测试目录](tests/README.md) |
| 查看当前预发布范围与外部集成边界 | [发布说明](docs/release-notes.md) |

仓库顶层目录划分：[`frontend/`](frontend/) 为 Web 工作台与接入网关；[`backend/`](backend/) 包含 Vector API、后台 Worker、数据接入、混合检索、Agent 运行时与评测服务；[`examples/`](examples/) 提供一键演示配置与测试夹具；[`tests/`](tests/) 汇总分层测试与生产 Compose 验收脚本。

[贡献指南](CONTRIBUTING.md#参与贡献) · [行为准则](CODE_OF_CONDUCT.md#行为准则) · [安全政策](SECURITY.md#安全政策) · [获取帮助](SUPPORT.md#获取帮助) · [更新记录](CHANGELOG.md#中文更新记录)

Vector RAG 自有代码基于 [MIT 许可证](LICENSE) 开源；内嵌组件与随包字体的授权条款见[第三方许可说明](docs/third-party.md)。
