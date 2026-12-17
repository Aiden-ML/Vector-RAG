# 第三方许可说明

**简体中文** · [English](third-party.en.md)

Vector RAG 的 Web 工作台与接入网关基于 LibreChat 二次开发，原始版权声明与 [MIT 许可证](../frontend/LICENSE)随前端源码完整保留。

后端使用 Agno 执行 Agent 循环，在 Vector 进程内通过 Haystack 完成普通文档切分、嵌入、Qdrant 写入与检索、提示渲染、精排序和对话生成。CocoIndex 和 Tree-sitter 用于代码切分与 AST 定位，dlt 用于增量抽取，Ragas 提供评测样本结构。Vector 负责租户隔离、图关系遍历、两阶段发布、引用核验、SQL 权限和评测流程。模块入口见[后端技术架构](../backend/docs/ARCHITECTURE.md)。

## 基于 Phoenix 的评测服务

Vector RAG 的 [Phoenix 评测服务](../backend/phoenix-evaluation)基于 Arize Phoenix 23.0.0 二次开发，加入了 Vector 的模型委托路由。上游基线为[提交 `c6430a4`](https://github.com/Arize-ai/phoenix/tree/c6430a4c5c862c5d5e2813394c3dce1c2c90ecaa)，[Elastic License 2.0](../backend/phoenix-evaluation/LICENSE) 和[知识产权声明](../backend/phoenix-evaluation/IP_NOTICE)随服务源码分发。Compose 启动定制服务。[Web](../frontend/api/server/index.js) · [EvalHub](../frontend/client/src/components/EvalHub/) · [Vector Assistant](../backend/phoenix-evaluation/src/phoenix/server/vector_assistant.py)

Langfuse 为可选的外部运行指标接收端。其余第三方运行库与精确锁定版本详见 `backend/uv.lock` 与 `frontend/package-lock.json`。

## 随包分发的网页字体

| 字体家族 | 界面用途 | 许可证文件 |
| --- | --- | --- |
| Inter | 正文界面与登录页字体 | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inter-OFL.txt) |
| Roboto Mono | 默认等宽代码与轨迹字体 | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/roboto-mono-OFL.txt) |
| Inconsolata | 可选主题等宽字体 | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inconsolata-OFL.txt) |

在遵守 SIL OFL 1.1 条款并随字体文件一并保留许可声明的前提下，上述字体可自由商用与再分发；CSS 回退栈中列出的系统字体由终端用户操作系统自行提供。详细条款说明可参考 [SIL 开放字体许可证 FAQ](https://openfontlicense.org/ofl-faq/)。

可选的本地事实核验支持两类社区模型：通用中英文三分类 NLI 模型（如基于 MIT 许可发布的 [mDeBERTa-v3-base-xnli-multilingual-nli-2mil7](https://huggingface.co/MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7)），以及 [MultiVerS](https://github.com/dwadden/multivers) 的 Longformer 联合分类检查点。仓库本身不随包分发任何模型权重，部署前请按实际使用场景核对对应模型与数据集许可。
