# 单元与契约测试

**简体中文** · [English](README.en.md)
在 `backend/` 运行 API 契约和冒烟测试：

```sh
uv sync --locked
uv run pytest -q tests/test_contracts.py tests/test_http_smoke_no_db.py
uv run pytest -q tests/test_demo_model_gateway.py
```

在 `frontend/` 安装依赖，构建共享包并运行前端与 API 单元测试：

```sh
npm ci
npm run build:packages
npm run test:client
npm run test:packages:api
```

组件测试随前端模块存放，后端用例位于 [backend/tests](../../backend/tests)。
