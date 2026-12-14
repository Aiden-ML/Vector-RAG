# 第三方许可说明

[English](third-party.md) · 简体中文

Vector RAG 的网页应用和网关基于 LibreChat 修改开发。原版权声明和 [MIT 许可证](../frontend/LICENSE)随源码保留。

Vector 使用 Agno 的 Agent 执行框架、Haystack 的异步管线、dlt 的增量采集和 Ragas 的评测数据类型。会话和工具编排、文档版本与引用、数据源同步规则及评分流程由 Vector 自己实现，入口见[后端架构](../backend/docs/ARCHITECTURE.md)。

## 评测服务

评测中台基于 Arize Phoenix 23.0.0 开发，对应[上游提交 `c6430a4`](https://github.com/Arize-ai/phoenix/tree/c6430a4c5c862c5d5e2813394c3dce1c2c90ecaa)。仓库内的[服务源码](../backend/phoenix-evaluation)包含 Vector 对评测助手的路由扩展，并保留上游的 [Elastic License 2.0 许可](../backend/phoenix-evaluation/LICENSE)和[权利声明](../backend/phoenix-evaluation/IP_NOTICE)。Compose 从这份源码构建 Python 服务，看板静态文件从同版本发布包提取并校验哈希。宿主机安装使用同一份源码，详见[环境指南](environment.zh-CN.md)。

Langfuse 是可选的外部指标接收服务。其余依赖及对应版本见 Python 和 Node 锁文件。

## 随包分发的网页字体

| 字体 | 用途 | 许可声明 |
| --- | --- | --- |
| Inter | 通用界面和登录页 | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inter-OFL.txt) |
| Roboto Mono | 默认等宽字体 | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/roboto-mono-OFL.txt) |
| Inconsolata | 可选的 ClickHouse 衍生主题 | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inconsolata-OFL.txt) |

遵守 OFL 条款时，可商用和重新分发。分发字体时应一并保留许可声明。回退字体列表中的系统字体由用户设备提供。具体条款见 [SIL 开放字体许可证常见问题](https://openfontlicense.org/ofl-faq/)。
