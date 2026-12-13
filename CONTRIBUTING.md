# Contributing to Vector RAG

English · [简体中文](#参与贡献)

1. Search [Issues](https://github.com/Aiden-ML/Vector-RAG/issues) before opening a new report. Include the version or commit, reproduction steps, expected behavior, and actual behavior. See the [security policy](SECURITY.md) for private vulnerability reports.
2. Start a focused branch from `dev`. Follow the surrounding code style and update both language versions of any affected Vector RAG documentation.
3. Run the relevant checks from the [test catalog](tests/README.md). Use disposable demo data and remove credentials and personal information from any logs you share.
4. Open a pull request against `dev`. Describe the change and what you verified. The maintainer integrates releases into `main`.

Use Simplified Chinese for comments and docstrings in Vector-owned source. Explain ownership checks, retry behavior, and side effects where they occur. Follow the existing language conventions for identifiers. Use the destination's name in provider adapters when it identifies a real dependency. Document public routes, configuration keys, and stored field names exactly as they work.

## 参与贡献

1. 提交前先搜索 [Issues](https://github.com/Aiden-ML/Vector-RAG/issues)。说明版本或提交号、复现步骤、预期行为和实际行为。安全漏洞请按[安全政策](SECURITY.md)私下提交。
2. 从 `dev` 建立任务分支，保持改动范围集中，并沿用现有代码风格。修改 Vector RAG 文档时，同步更新中英文版本。
3. 根据[测试目录](tests/README.zh-CN.md)运行相关检查。使用可丢弃的演示数据，并从分享的日志中移除凭据及个人信息。
4. 向 `dev` 提交 PR，写清改动和验证结果。维护者将发布版本合入 `main`。

Vector 自有源码的注释和文档字符串用简体中文。涉及权限、重试或状态变更时，在对应实现处说明原因和影响。标识符沿用各语言的命名规范。适配器名称可以标明实际依赖，文档中的接口路径、配置键和存储字段照实际值书写。
