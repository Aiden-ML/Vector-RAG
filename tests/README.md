# Test catalog

English · [简体中文](README.zh-CN.md)

Run commands from the directory specified below. The test catalog links to the suites where their build tools discover them.

| Level | Entry | Evidence |
| --- | --- | --- |
| Unit and contract | [Unit tests](unit/README.md) | Types, auth and UI behavior, and HTTP contracts |
| Integration | [Integration tests](integration/README.md) | Real PostgreSQL, Qdrant, worker, retrieval, and evaluation |
| System | [System tests](system/README.md) | Application workflows and browser interaction |
| Delivery | [Delivery checks](delivery/README.md) | Build, Compose, demo walkthrough, and release record |

Use an isolated database for integration and system tests. Use the generated demo data to validate the delivery without real organization data.
