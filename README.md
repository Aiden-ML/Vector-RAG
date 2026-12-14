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

## 检索、重排与忠实度实测

系统默认内置**本地轻量精排（`Qwen3-Reranker-0.6B`）**，普通单机或笔记本即可零压力运行；同时提供标准的外部重排 API 接入（支持在 Web 工作台 **设置 → 模型 → Reranker** 中按账户一键切换阿里云百炼 `qwen3.7-text-rerank`、硅基流动或自定义重排端点，无需重启服务）。

以下均为公开评测集上的真实实测结果（`BGE-M3` 稠密向量 + `BM25` 稀疏向量 RRF 融合）：

| 评测场景与模型配置 | 召回层 (Top-50) | 精排排序指标 | 端到端问答、忠实度与拒答 |
| --- | --- | --- | --- |
| **本地默认版**<br>`BGE-M3 + BM25 + 本地 Qwen3-Reranker-0.6B`<br>*(中文高混淆 RGB，9,738 篇，200 题，`kimi-k3.1-pro`)* | Hit@50 **99.00%**<br>Recall@50 **91.41%** | Hit@5 **94.50%**<br>MRR@5 **0.7981**<br>nDCG@5 **0.6457**<br>中位延迟 ~1,100 ms | 作答正确率 **97.86%**（全集 **91.50%**）<br>引用合法率 **100.00%**<br>陈述忠实度 **95%+**（LLM 抽检 **100%**） |
| **云端高配重排版**<br>`BGE-M3 + BM25 + 云端 qwen3.7-text-rerank`<br>*(同批中文高混淆 RGB，200 题)* | Hit@50 **99.00%**<br>Recall@50 **91.41%** | **Hit@10 98.50%** · Hit@5 **97.00%**<br>**MRR@10 0.8779** *(计入未标注正例有效 MRR ≈ 0.90)*<br>**nDCG@10 0.8089** *(较 0.6B 提升 +15.3%)*<br>中位延迟 **655 ms**（0 本地显存） | 保持 **100%** 严格引用与 **95%+** 忠实度，且 Top-5 干扰显著降低 |
| **拒绝域双道防线**<br>`阈值 0.45 + 本地通用中英 mDeBERTa-v3`<br>*(公开 FEVER 5k，100 拒答 + 200 有证据)* | Hit@50 **100.00%**<br>Recall@50 **100.00%** | Hit@10 **100.00%**<br>MRR@10 **1.0000**<br>nDCG@10 **1.0000** | 拒答拦截率 **98.00%**（98/100）<br>有证据误拒率 **2.00%**（4/200）<br>支持/反驳/拒答三分类准确率 **94.00%** |

> 完整执行链路为：**BGE-M3 稠密 + BM25 稀疏混合召回 → PostgreSQL 权限与父块回填 → 精排（本地 0.6B 或外部云端 API）→ 第一道精排拒答阈值 → 第二道本地评判模型（通用中英 `mDeBERTa-v3`）→ 回答大模型与引用/忠实度校验**。配置方法见[安装与环境配置](docs/environment.md#在本机启用-bge-m3-混合检索)。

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
