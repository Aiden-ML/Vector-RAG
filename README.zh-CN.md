# Vector RAG

[English](README.md) · 简体中文

Vector RAG 是一个自托管工作台。你可以在对话中使用文档、业务数据库和工具，并在数据中台管理这些资源。评测中台基于 Arize Phoenix 开发，为 Vector RAG 自身的 Agent 和 RAG 链路提供追踪、数据集回归和评分。

## 启动本地演示

安装 Python 3.12 和 Docker Compose v2.24 或更新版本。在新克隆的目录中运行：

```sh
python examples/configure.py
docker compose --profile demo --profile app up --build -d
```

打开 [Vector RAG](http://127.0.0.1:3080)，注册本地演示账户，登录后跟随[演示指南](examples/README.zh-CN.md)。演示使用模拟数据和本地模型服务。要评估真实模型的回答，请配置自己的模型。

## 文档

- [安装与环境配置](docs/environment.zh-CN.md)
- [使用指南](docs/user-guide.zh-CN.md)
- [维护与发布](docs/maintenance.zh-CN.md)
- [架构](backend/docs/ARCHITECTURE.md)
- [演示](examples/README.zh-CN.md)
- [测试目录与运行命令](tests/README.zh-CN.md)
- [发布说明](docs/release-notes.zh-CN.md)
- [第三方许可说明](docs/third-party.zh-CN.md)

## 仓库结构

| 目录 | 内容 |
| --- | --- |
| `frontend/` | 基于 LibreChat 的 Vector 网页应用和网关 |
| `backend/` | Vector API、Worker、数据导入、检索、Agent 和评测 |
| `examples/` | 演示配置、模拟业务数据和操作步骤 |
| `tests/` | 按验证层级整理的测试入口 |
| `docs/` | 安装、使用、维护与第三方许可说明 |

[贡献指南](CONTRIBUTING.md#参与贡献) · [行为准则](CODE_OF_CONDUCT.md#行为准则) · [安全政策](SECURITY.md#安全政策) · [获取帮助](SUPPORT.md#获取帮助) · [更新记录](CHANGELOG.md#中文更新记录)

Vector RAG 自有代码采用 [MIT 许可证](LICENSE)。第三方代码保留原许可证。各核心组件和字体的许可见[第三方许可说明](docs/third-party.zh-CN.md)。
