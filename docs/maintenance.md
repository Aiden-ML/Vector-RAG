# Maintenance and release

## Check services

```sh
docker compose --profile app ps
docker compose logs --tail 100 web api worker phoenix
curl --fail http://127.0.0.1:3080/health
curl --fail http://127.0.0.1:8000/health/ready
```

If the API is still starting, check database migration, the worker, and Qdrant. If the evaluation workspace is unavailable, check the Phoenix health status and the gateway's `PHOENIX_URL`. External databases, MCP servers, and Langfuse connect when a workflow uses them.

## Protect data

Back up MongoDB, PostgreSQL, Qdrant, original documents, and Phoenix data. Store the signing and encryption keys independently from backups. Restore to an isolated deployment and confirm that a test account can open data and render a trace. Keep Compose volumes when you stop or update the service.

## Release

1. Freeze the candidate and review tracked changes for credentials and generated data.
2. Run the [delivery checks](../tests/README.md) and the [guided demo](../examples/README.md).
3. Check the published source and third-party notices.
4. Record the commit and any unverified integration in the release notes.
5. Publish a GitHub pre-release after the candidate reaches `main`.
