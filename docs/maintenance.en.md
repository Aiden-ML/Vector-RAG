# Maintenance and release

[简体中文](maintenance.md) · **English**
## Check services

```sh
docker compose --profile app ps
docker compose logs --tail 100 web api worker phoenix
curl --fail http://127.0.0.1:3080/health
curl --fail http://127.0.0.1:8000/health/ready
```

Keep the gateway, Vector API, worker, storage services, and the evaluation service running
with the application. If the API is still starting, check database migration,
the worker, and Qdrant. If the evaluation workspace is unavailable, check
the evaluation service health and the gateway's `PHOENIX_URL`.

Vector opens connections to external databases for a probe, query, or sync
and closes them when the operation ends. An Agent turn opens the requested
MCP sessions and closes them when the turn ends. The remote operators
control the database and MCP server processes.

## Protect data

Back up MongoDB, PostgreSQL, Qdrant, original documents, and the evaluation service data. Store the signing and encryption keys independently from backups. Restore to an isolated deployment and confirm that a test account can open data and render a trace. Keep Compose volumes when you stop or update the service.

## Release

1. Freeze the candidate and review tracked changes for credentials and generated data.
2. Run the [delivery checks](../tests/README.en.md) and the [guided demo](../examples/README.en.md).
3. Check the published source and third-party notices.
4. Record the commit and any unverified integration in the release notes.
5. Publish a GitHub pre-release after the candidate reaches `main`.
