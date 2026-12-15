# 维护与发布

**简体中文** · [English](maintenance.en.md)

## 服务状态巡检

```sh
docker compose --profile app ps
docker compose logs --tail 100 web api worker
curl --fail http://127.0.0.1:3080/health
curl --fail http://127.0.0.1:8000/health/ready
```

正常运行期间，Web 网关、Vector API、Worker、各存储实例（MongoDB / PostgreSQL / Qdrant）均应处于 `healthy` 或 `running` 状态：
- **API 长时间停留在启动或 `503` 状态**：优先检查 Alembic 数据库迁移日志、PostgreSQL 与 Qdrant 连通性，以及 Worker 是否正常消费队列。
- **评测看板无法打开**：检查 Vector API 和数据库迁移日志。实验长时间排队时，检查 Worker 和它连接的 PostgreSQL。
- **外部连接与 MCP 进程**：Vector 仅在探测、查询或同步期间按需连接外部业务库，Agent 也仅在单轮对话期间打开被选中的外部 MCP 会话，结束后立即释放；外部数据库与独立 MCP 服务进程本身的启停由对应服务宿主负责维护。

## 数据备份与恢复演练

### 升级检索索引

已有文档的部署先停止旧版 API 和 Worker，备份 PostgreSQL、Qdrant 和原件目录。保持数据存储运行，在新版后端环境执行 `vector-migrate-index`。Compose 部署可执行 `docker compose --profile app run --rm --no-deps --build api vector-migrate-index`。迁移复用已有稠密和稀疏向量，保留逻辑切片 ID、发布版本和可见性字段。校验通过后再启动新版 API 和 Worker。

旧集合在验收期间供回滚使用。新版只对 `vector_chunks` 读写。清理旧集合前先完成备份。全新部署在启动时自动创建索引。

定期备份MongoDB、PostgreSQL、Qdrant 数据卷和本地原件目录 `data/originals`。评测数据集、轨迹和实验结果保存在 PostgreSQL 中。

- **密钥分离保管**：签名密钥（`JWT_SECRET`、`VRAG_JWT_SECRET`）与凭据加密密钥（`CREDS_KEY`、`VRAG_FERNET_KEY`）须与数据备份分开安全存储；丢失加密密钥将导致备份中的外部连接串与模型 API Key 无法解密。
- **隔离恢复验证**：升级或迁移前，先在独立隔离环境中演练备份恢复，使用测试账号登录确认知识库检索、外部库连接与历史评测轨迹均可正常读取渲染。日常启停或滚动更新容器时请勿加 `-v` 参数，以免误删 Compose 数据卷。

## 版本发布检查清单

1. 冻结发布候选分支，核查 Git 跟踪文件，确保未混入本地凭据、私钥或临时生成物。
2. 按序执行[交付检查](../tests/README.md)与[操作演示](../examples/README.md)中的端到端验证。
3. 核对随包分发的源码范围与[第三方许可说明](third-party.md)。
4. 在[发布说明](release-notes.md)中记录本次提交哈希，以及因缺少真实外部凭据而未在预发布环境实测的外部集成项。
5. 候选分支合入 `main` 后，在 GitHub 创建对应的预发布版本（Pre-release）。
