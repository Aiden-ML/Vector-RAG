# Unit and contract tests

English · [简体中文](README.zh-CN.md)

Run the API contract smoke tests from `backend/`:

```sh
uv sync --locked
uv run pytest -q tests/test_contracts.py tests/test_http_smoke_no_db.py
uv run pytest -q tests/test_demo_model_gateway.py
```

Run frontend and API unit suites from `frontend/` after installing dependencies and building shared packages:

```sh
npm ci
npm run build:packages
npm run test:client
npm run test:packages:api
```

Component tests live beside the frontend modules. Backend tests live in [backend/tests](../../backend/tests).
