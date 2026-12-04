# Vector RAG

English · [简体中文](README.zh-CN.md)

Vector RAG is a self-hosted workspace for conversations that use documents, business databases, and tools. The data workspace manages those sources. The evaluation workspace uses Phoenix to inspect and evaluate this application's own runs.

## Run the local demo

Install Python 3.12 and Docker with Compose v2.24 or later. In a new checkout, run:

```sh
python examples/configure.py
docker compose --profile demo --profile app up --build -d
```

Open [Vector RAG](http://127.0.0.1:3080). Register a local demo account, sign in, and follow the [guided demo](examples/README.md). The demo uses synthetic data and a local model fixture. Use your own model configuration to evaluate real model responses.

## Documentation

- [Installation and environment](docs/environment.md)
- [User guide](docs/user-guide.md)
- [Maintenance and release](docs/maintenance.md)
- [Architecture](backend/docs/ARCHITECTURE.en.md)
- [Examples](examples/README.md)
- [Test catalog and commands](tests/README.md)
- [Release notes](docs/release-notes.md)
- [Third-party notices](docs/third-party.md)

## Repository layout

| Directory | Contents |
| --- | --- |
| `frontend/` | Vector web app and gateway, based on LibreChat |
| `backend/` | Vector API, background worker, ingestion, retrieval, agent, and evaluation |
| `examples/` | Demo configuration, synthetic business data, and guided scenarios |
| `tests/` | Test commands grouped by verification level |
| `docs/` | Installation, use, operations, and third-party notices |

[Contributing](CONTRIBUTING.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Security](SECURITY.md) · [Support](SUPPORT.md) · [Changelog](CHANGELOG.md)

Vector RAG code is available under the [MIT License](LICENSE). The original license notices remain with third-party code. See [third-party notices](docs/third-party.md) for the fonts and core components.
