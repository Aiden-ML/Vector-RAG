# Maintenance and Release

[简体中文](maintenance.md) · **English**

## Service health checks

```sh
docker compose --profile app ps
docker compose --profile app logs --tail 100 web api worker phoenix
curl --fail http://127.0.0.1:3080/readyz
curl --fail http://127.0.0.1:3080/phoenix/healthz
curl --fail http://127.0.0.1:3080/phoenix/vector-assistant/status
curl --fail http://127.0.0.1:8000/health/ready
```

Keep the web gateway, Vector API, background worker, data stores (MongoDB, PostgreSQL, Qdrant) running together:
- **API stuck starting or returning HTTP 503:** Check Alembic migration logs, PostgreSQL and Qdrant reachability, and worker container logs.
- **Evaluation**　Check the gateway and Phoenix if the dashboard fails. Expect `routing=vector` and test a model call. For queued Vector runs check the worker and PostgreSQL.
- **External databases and MCP servers:** Vector opens external database connections only during probes, read-only queries, or sync jobs, and opens external MCP sessions only for the active Agent turn. Remote database and MCP server processes are managed by their own hosts.

## Backups and recovery drills

### Upgrade the Vector search index

If an existing deployment has indexed documents, stop the old API and worker before the upgrade. Back up PostgreSQL, Qdrant and the original documents. Keep the data stores running and run `vector-migrate-index` using the new backend environment. For Compose, use `docker compose --profile app run --rm --no-deps --build api vector-migrate-index`. The migration copies the existing dense and sparse vectors without calling the embedding model and preserves logical chunk IDs, versions and visibility metadata. The new API and worker can start after the migration verifies the active index.

Retain old collections for rollback. Check the active collection, typically `vector_chunks` or `vector_chunks_m3_bm25` for M3 with BM25. Include any graph indexes.

Back up MongoDB, PostgreSQL, Qdrant, `VRAG_ORIGINALS_PATH` and the separate `phoenixdata` volume at a consistent point. PostgreSQL contains Vector regression records. Restoring Phoenix experiments requires Phoenix storage too.

- **Separate key custody:** Store signing keys (`JWT_SECRET`, `VRAG_JWT_SECRET`) and encryption keys (`CREDS_KEY`, `VRAG_FERNET_KEY`) separately from data backups; encrypted database DSNs and saved model API keys cannot be recovered without the original keys.
- **Restore verification:** Periodically restore backups into an isolated environment and verify with a test account that knowledge search, database connections, and trace rendering work as expected. Preserve Compose volumes when stopping or updating containers (avoid `docker compose down -v`).

## Release checklist

1. Freeze the release candidate and audit tracked files to ensure no credentials, private keys, or generated artifacts are committed.
2. Run the suites in the [test catalog](../tests/README.en.md) and walk through the [guided demo](../examples/README.en.md).
3. Verify distributed sources against [third-party notices](third-party.en.md).
4. Record the target commit SHA and any external integrations requiring customer-supplied credentials in the [verification notes](release-notes.en.md).
5. Merge the candidate into `main` and publish the GitHub pre-release.
