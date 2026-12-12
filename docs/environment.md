# Installation and environment

## Requirements

- Docker Engine and Compose v2.20 or later for the packaged services.
- Python 3.12 for the demo configuration script and API tests.
- Node.js 24 and npm for a source build of the web app. Use the npm version listed in `frontend/package.json`.

Run the [demo quick start](../README.md#run-the-local-demo) on a new checkout. The Compose app profile starts the gateway, MongoDB, Vector API, worker, PostgreSQL, Qdrant, and Phoenix. The user-facing gateway listens on loopback port 3080. The Vector API and Phoenix also publish loopback ports for local inspection.

## Configure a standalone installation

1. Create `frontend/.env` and `backend/.env` from their respective example files.
2. Set distinct web signing keys and encryption keys. Keep `VRAG_JWT_SECRET` in the root `.env` so Compose supplies the same key to the gateway and Vector API.
3. Set the embedding endpoint, key, and model in `backend/.env`. Configure the chat model in the application settings after signing in.
4. Set `VRAG_ENVIRONMENT=production` and `VRAG_ALLOW_DEBUG_HEADER=false`.
5. Set `VRAG_CONTAINER_DATABASE_URL` and `VRAG_POSTGRES_PASSWORD` in the root `.env` if you use a custom database password. Use an encoded password in the URL.
6. Run `docker compose --profile app up --build -d`.

For a reverse proxy, set `VECTOR_PUBLIC_URL` to the public HTTPS origin. Forward the application and `/phoenix` through the same gateway, and keep database and evaluator ports private. Set the allowed network ranges for external database and web access to the services that the deployment uses. See [maintenance](maintenance.md) for process and volume checks.

## Run a source build

If you run the gateway outside Docker, provide MongoDB and the Vector dependencies separately. Set `MONGO_URI`, `VECTOR_API_URL`, and `PHOENIX_URL` in `frontend/.env`. Set `VRAG_JWT_SECRET` there to the same value that the Vector API uses. From `frontend/`, run:

```sh
npm ci
npm run frontend
npm run backend
```

Open the configured gateway port, which defaults to 3080. The gateway serves the production web build. The Vite preview server is not required.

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
