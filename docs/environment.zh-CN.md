# 安装与环境配置

[English](environment.md) · 简体中文

## 环境要求

- 容器部署需要 Docker Engine 和 Compose v2.24 或更新版本。
- 演示配置脚本和 API 测试需要 Python 3.12。
- 前端源码构建需要 Node.js 24 和 npm。npm 版本以 `frontend/package.json` 为准。

在新克隆的目录中运行[快速演示](../README.md#启动本地演示)。Compose 的 `app` profile 启动网关、MongoDB、Vector API、Worker、PostgreSQL、Qdrant 和评测服务。用户网关的回环端口为 3080。Vector API 和评测服务也提供用于本地诊断的回环端口。

## 配置独立部署

1. 根据环境变量示例分别创建 `frontend/.env` 和 `backend/.env`。
2. 为网页应用分别设置签名和加密密钥。将 `VRAG_JWT_SECRET` 保存在根目录 `.env`，Compose 会把同一个值提供给网关和 Vector API。
   用下方命令生成独立的 Fernet 密钥，把输出填入 `backend/.env` 的 `VRAG_FERNET_KEY`。服务重启时继续使用原密钥，以便读取已保存的凭据。

   ```sh
   python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
   ```

3. 在 `backend/.env` 配置嵌入服务地址、密钥和模型。登录后在应用设置中配置对话模型。
4. 设置 `VRAG_ENVIRONMENT=production` 和 `VRAG_ALLOW_DEBUG_HEADER=false`。
5. 如采用自定义数据库密码，在根目录 `.env` 设置 `VRAG_CONTAINER_DATABASE_URL` 和 `VRAG_POSTGRES_PASSWORD`。连接 URL 中的密码需进行 URL 编码。
6. 运行 `docker compose --profile app up --build -d`。

使用反向代理时，把 `VECTOR_PUBLIC_URL` 设为对外的 HTTPS 源地址。应用和 `/phoenix` 应经由同一网关转发，数据库和评测器端口保持私有。外部数据库和网页访问的网络范围按实际接入限制。进程和数据卷管理见[维护指南](maintenance.zh-CN.md)。

## 从源码运行

在宿主机回环地址启动 PostgreSQL 16、Qdrant 1.16.3 和 MongoDB。创建空的 `vector_rag` 数据库及可执行迁移的数据库用户。在 `backend/.env` 中把 `VRAG_DATABASE_URL` 和 `VRAG_QDRANT_URL` 指向宿主机，同时配置 Vector 签名密钥、加密密钥和嵌入服务。新部署可使用上方命令生成 Fernet 密钥。

从 `backend/` 安装锁定依赖并执行迁移：

```sh
uv sync --locked
uv run alembic upgrade head
```

在两个终端中，从 `backend/` 分别执行 `uv run vector-api` 和 `uv run vector-worker`。两个进程共用同一份环境配置。

从 `backend/phoenix-evaluation` 构建评测服务，先为它创建独立的 Python 环境。

```sh
python -m venv .venv
# 先激活 .venv，再运行以下命令。
python fetch_dashboard.py src/phoenix/server/static
python -m pip install ".[pg]"
```

本地回环实例设置 `PHOENIX_HOST=127.0.0.1`、`PHOENIX_HOST_ROOT_PATH=/phoenix`、`PHOENIX_PORT=6006` 和 `PHOENIX_ENABLE_AUTH=false`。把 `VECTOR_ASSISTANT_MODEL_URL` 指向 Vector API 的 `/v1/eval/assistant-model`，然后运行 `python -m phoenix.server.main serve`。在 `backend/.env` 中设置 `VRAG_PHOENIX_API_URL=http://127.0.0.1:6006` 和 `VRAG_PHOENIX_COLLECTOR_ENDPOINT=http://127.0.0.1:6006/v1/traces`。如果 API 和 Worker 已运行，请重启它们。

在 `frontend/.env` 中设置 `MONGO_URI`、`VECTOR_API_URL` 和 `PHOENIX_URL`，使用与 Vector API 相同的 `VRAG_JWT_SECRET`，并配置下表中的网页签名与加密密钥。从 `frontend/` 构建并启动网关：

```sh
npm ci
npm run frontend
npm run backend
```

打开网关地址，默认端口为 3080。网关直接提供生产构建资源。使用本地测试账户，通过[浏览器验收](../tests/delivery/README.zh-CN.md#宿主机浏览器验收)检查网关和评测服务。

## 启用外部指标导出

为部署配置一个外部指标连接。宿主机部署在 `backend/.env` 中设置 `VRAG_LANGFUSE_RELAY_ENDPOINT=http://127.0.0.1:3080/internal/vector/langfuse/v1/traces`。Compose 部署在根目录 `.env` 设置 `VRAG_CONTAINER_LANGFUSE_RELAY_ENDPOINT=http://web:3080/internal/vector/langfuse/v1/traces`。演示配置生成器会写入 Compose 地址。

修改后重启 API 和 Worker。使用有外部连接管理权限的管理员账户登录，在评测看板启用连接。网关读取已保存的项目密钥，通过 OpenTelemetry 发送耗时、状态和计数。完整轨迹保存在评测服务。中继使用共享 Vector 签名密钥，按租户路由的部署会跳过此中继。

## 关键配置

| 配置 | 用途 |
| --- | --- |
| `JWT_SECRET`、`JWT_REFRESH_SECRET` | 网页登录和会话刷新签名，放在 `frontend/.env` |
| `CREDS_KEY`、`CREDS_IV` | 网页端凭据存储 |
| `VRAG_JWT_SECRET` | 网关与 Vector API 共用的签名密钥 |
| `VRAG_FERNET_KEY` | Vector 服务凭据加密 |
| `VRAG_EMBEDDING_BASE_URL`、`VRAG_EMBEDDING_API_KEY`、`VRAG_EMBEDDING_MODEL` | 嵌入服务地址和模型 |
| `VRAG_EXTERNAL_DB_CIDRS`、`VRAG_WEB_ALLOWED_CIDRS` | 为已配置集成显式设置可访问的网络范围 |

请将这些值保存在 Git 忽略的配置文件或部署的密钥管理服务中。演示配置生成器遇到现有文件会停止。
