# 交付检查

[English](README.md) · 简体中文

1. 在新克隆的目录中按[环境指南](../../docs/environment.zh-CN.md)配置。
2. 使用本地配置运行 `docker compose --profile demo --profile app config --quiet`。
3. 在 `frontend/` 用 `npm run frontend` 构建网页端。
4. 针对交付候选执行[系统测试](../system/README.zh-CN.md)。
5. 记录提交号、每个演示场景的结果及因外部配置或凭据缺失而跳过的项目。

发布顺序和健康检查见[维护指南](../../docs/maintenance.zh-CN.md)。

## 验证生产 Compose

使用隔离的 Linux 环境，准备 Docker Compose、Python 3.12、Node.js 24 和一个干净的代码检出。安装浏览器依赖后，从根目录运行：

```sh
cd frontend
npm ci
npx playwright install --with-deps chromium
cd ..
bash tests/delivery/check-compose.sh
```

脚本生成演示配置和临时 Compose 项目，构建生产镜像，检查网关、Phoenix、样例订单查询与同步、SAP 示例和浏览器流程。结束时自动移除验收用容器和卷。设 `VECTOR_DELIVERY_CHECK_PUBLIC_WEB=1` 可同时验证 Agent 读取 IANA 公网页面，API 容器需要可用的公网 DNS 与 HTTPS。

## 宿主机浏览器验收

按[源码运行说明](../../docs/environment.zh-CN.md#从源码运行)启动隔离网关、Vector API、Worker 和 Phoenix，并启用本地注册。测试会在测试数据库中创建一个账户和一个知识库。在 `frontend/` 安装依赖后安装 Chromium，然后从根目录运行。网关端口不同可传入完整地址。

```sh
cd frontend
npx playwright install chromium
cd ..
node tests/delivery/check-web.cjs http://127.0.0.1:3080
```

脚本通过浏览器登录，验证密码恢复入口、历史侧栏、知识库创建、文档发布和 Phoenix 导航。

如需验证模型选择、流式对话和刷新后的历史，从 `backend/` 用 `uv run python demo/demo_model_gateway.py --port 18990` 启动演示模型，再把模型地址作为第二个参数。

```sh
node tests/delivery/check-web.cjs http://127.0.0.1:3080 http://127.0.0.1:18990/v1
```

如果 Vector API 能从回环地址访问[订单样例数据库](../../examples/README.zh-CN.md#连接样例数据库)，可把 PostgreSQL 端口作为第三个参数。脚本会探测数据库，并在测试账户中保存只读连接。

```sh
node tests/delivery/check-web.cjs http://127.0.0.1:3080 http://127.0.0.1:18990/v1 55433
```
