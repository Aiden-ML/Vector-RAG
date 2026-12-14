# Installation and environment

English · [简体中文](environment.zh-CN.md)

## Requirements

- Docker Engine and Compose v2.24 or later for the packaged services.
- Python 3.12 for the demo configuration script and API tests.
- Node.js 24 and npm for a source build of the web app. Use the npm version listed in `frontend/package.json`.

Run the [demo quick start](../README.md#english) on a new checkout. The Compose app profile starts the gateway, MongoDB, Vector API, worker, PostgreSQL, Qdrant, and the evaluation service. The user-facing gateway listens on loopback port 3080. The Vector API and the evaluation service also publish loopback ports for local inspection.

## Configure a standalone installation

1. Create `frontend/.env` and `backend/.env` from their respective example files.
2. Set distinct web signing keys and encryption keys. Keep `VRAG_JWT_SECRET` in the root `.env` so Compose supplies the same key to the gateway and Vector API.
   Generate a separate Fernet key with the command below and put its output in `VRAG_FERNET_KEY` in `backend/.env`. Keep this key stable across restarts so the API can read stored credentials.

   ```sh
   python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
   ```

3. Set the embedding endpoint, key, and model in `backend/.env`. Configure the chat model in the application settings after signing in.
4. Set `VRAG_ENVIRONMENT=production` and `VRAG_ALLOW_DEBUG_HEADER=false`.
5. Set `VRAG_CONTAINER_DATABASE_URL` and `VRAG_POSTGRES_PASSWORD` in the root `.env` if you use a custom database password. Use an encoded password in the URL.
6. Run `docker compose --profile app up --build -d`.

For a reverse proxy, set `VECTOR_PUBLIC_URL` to the public HTTPS origin. Forward the application and `/phoenix` through the same gateway, and keep database and evaluator ports private. Set the allowed network ranges for external database and web access to the services that the deployment uses. See [maintenance](maintenance.md) for process and volume checks.

## Run a source build

On the host, start PostgreSQL 16, Qdrant 1.16.3, and MongoDB on loopback.
Create an empty `vector_rag` database and a database user that can run its
migrations. Set `VRAG_DATABASE_URL` and `VRAG_QDRANT_URL` in `backend/.env`
to the host addresses. Also set the Vector signing key, encryption key,
and embedding provider in that file. Use the same Fernet key generation command above for a new host deployment.

From `backend/`, install the locked dependencies and run the database migrations.

```sh
uv sync --locked
uv run alembic upgrade head
```

Start `uv run vector-api` and `uv run vector-worker` in separate terminals
from `backend/`. Use the same environment file for both processes.

Build the evaluation service from `backend/phoenix-evaluation` in a separate Python environment. From that directory, run:

```sh
python -m venv .venv
# Activate .venv before running these commands.
python fetch_dashboard.py src/phoenix/server/static
python -m pip install ".[pg]"
```

Set `PHOENIX_HOST=127.0.0.1`, `PHOENIX_HOST_ROOT_PATH=/phoenix`,
`PHOENIX_PORT=6006`, and `PHOENIX_ENABLE_AUTH=false` for this loopback
instance. Set `VECTOR_ASSISTANT_MODEL_URL` to the API's
`/v1/eval/assistant-model` address, then run `python -m phoenix.server.main serve`. Set `VRAG_PHOENIX_API_URL` in
`backend/.env` to `http://127.0.0.1:6006` and
`VRAG_PHOENIX_COLLECTOR_ENDPOINT` to `http://127.0.0.1:6006/v1/traces`.
Restart the API and worker if they already run.

In `frontend/.env`, set `MONGO_URI`, `VECTOR_API_URL`, and
`PHOENIX_URL` to the host addresses. Use the same `VRAG_JWT_SECRET`
as the Vector API. Set the web signing and encryption keys listed below.
From `frontend/`, run the source build and start the gateway.

```sh
npm ci
npm run frontend
npm run backend
```

Open the configured gateway port, which defaults to 3080. The gateway serves the production web build. The Vite preview server is not required.

Use the [delivery browser check](../tests/delivery/README.md#browser-check-on-a-host-installation)
to verify the gateway and the evaluation service with a local test account.

## Enable external metrics export

Configure one external metrics connection per deployment. In a host installation, set
`VRAG_LANGFUSE_RELAY_ENDPOINT` in `backend/.env` to the gateway's
`http://127.0.0.1:3080/internal/vector/langfuse/v1/traces` address. With
Compose, set `VRAG_CONTAINER_LANGFUSE_RELAY_ENDPOINT` in the root `.env`
to `http://web:3080/internal/vector/langfuse/v1/traces`. The demo
configuration generator sets the Compose address.

Restart the API and worker after changing this setting. Sign in as an administrator
with permission to manage the external connection and enable the connection in the Evaluation Dashboard. The gateway reads the
stored project keys and sends run timing, status, and counts by
OpenTelemetry. The evaluation service retains the full traces. The relay requires the
shared Vector signing key and skips tenant-routed deployments.

## Key settings

| Setting | Purpose |
| --- | --- |
| `JWT_SECRET`, `JWT_REFRESH_SECRET` | Web sign-in and refresh session signing in `frontend/.env` |
| `CREDS_KEY`, `CREDS_IV` | Web credential storage |
| `VRAG_JWT_SECRET` | Shared gateway-to-Vector signing key |
| `VRAG_FERNET_KEY` | Encryption for Vector service credentials |
| `VRAG_EMBEDDING_BASE_URL`, `VRAG_EMBEDDING_API_KEY`, `VRAG_EMBEDDING_MODEL` | Embedding endpoint and model |
| `VRAG_EXTERNAL_DB_CIDRS`, `VRAG_WEB_ALLOWED_CIDRS` | Optional explicit network access for configured integrations |

Keep these values in ignored environment files or in the deployment secret store. The example configuration generator refuses to replace existing files.
