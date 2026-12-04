# 维护与发布

[English](maintenance.md) · 简体中文

## 检查服务

```sh
docker compose --profile app ps
docker compose logs --tail 100 web api worker phoenix
curl --fail http://127.0.0.1:3080/health
curl --fail http://127.0.0.1:8000/health/ready
```

应用运行期间，网关、Vector API、Worker、存储和 Phoenix 应一同运行。API 一直处于启动状态时，检查数据库迁移、Worker 和 Qdrant。评测工作台打开失败时，检查 Phoenix 健康状态和网关的 `PHOENIX_URL`。

Vector 在探测、查询或同步时连接外部数据库，操作结束后关闭连接。Agent 只为当前轮次打开请求的 MCP 会话，并在结束时关闭。外部数据库和 MCP 进程由对应服务的运维人员管理。

## 保护数据

备份 MongoDB、PostgreSQL、Qdrant、文档原件和 Phoenix 数据。签名和加密密钥应与备份分别保管。在隔离环境试恢复，使用测试账户确认可读取数据并渲染轨迹。停止或更新服务时保留 Compose 数据卷。

## 发布

1. 冻结候选版本，检查跟踪文件中的凭据和生成数据。
2. 运行[交付检查](../tests/README.zh-CN.md)和[操作演示](../examples/README.zh-CN.md)。
3. 核对发布源码和第三方许可声明。
4. 在发布说明中记录提交号和未验证的外部集成。
5. 候选合入 `main` 后发布 GitHub 预发布版本。
