# 测试目录

[English](README.md) · 简体中文

从各文档指定的目录运行命令。测试目录链接至各构建工具实际发现用例的位置。

| 层级 | 入口 | 覆盖 |
| --- | --- | --- |
| 单元与契约 | [单元测试](unit/README.zh-CN.md) | 类型、认证、前端交互与 HTTP 契约 |
| 集成 | [集成测试](integration/README.zh-CN.md) | PostgreSQL、Qdrant、Worker、检索和评测 |
| 系统 | [系统测试](system/README.zh-CN.md) | 应用流程和浏览器交互 |
| 交付 | [交付检查](delivery/README.zh-CN.md) | 构建、Compose、演示操作和发布记录 |

集成和系统测试使用独立数据库。交付验收使用生成的演示数据。
