# Third-party notices

English · [简体中文](third-party.zh-CN.md)

The Vector RAG web app and gateway are modified versions of LibreChat. The original copyright and [MIT license](../frontend/LICENSE) accompany the source.

Vector uses Agno for agent execution, Haystack for asynchronous pipelines, dlt for incremental extraction, and Ragas for evaluation data types. Vector owns session and tool orchestration, document versioning and citations, source sync rules, and scoring. The [backend architecture](../backend/docs/ARCHITECTURE.en.md) links to those implementations.

## Evaluation service

Vector RAG's evaluation platform is built on Arize Phoenix 23.0.0 at [upstream revision `c6430a4`](https://github.com/Arize-ai/phoenix/tree/c6430a4c5c862c5d5e2813394c3dce1c2c90ecaa). The [service source](../backend/phoenix-evaluation) includes Vector's assistant routing changes and retains the upstream [Elastic License 2.0](../backend/phoenix-evaluation/LICENSE) and [notices](../backend/phoenix-evaluation/IP_NOTICE). Compose builds the Python service from this source. The dashboard's static files come from the hash-verified wheel for the same upstream release. The [environment guide](environment.md) covers building the same source on a host.

Langfuse is an optional destination for external metrics. The Python and Node lock files identify the other dependencies and their installed versions.

## Bundled web fonts

| Family | Use | Notice |
| --- | --- | --- |
| Inter | General interface and login | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inter-OFL.txt) |
| Roboto Mono | Default monospace text | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/roboto-mono-OFL.txt) |
| Inconsolata | Optional ClickHouse-derived theme | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inconsolata-OFL.txt) |

These notices permit commercial use and redistribution under the OFL terms. Keep the notices with the font files. System font names in fallback stacks refer to fonts installed on the user's device. For terms, see the [SIL Open Font License FAQ](https://openfontlicense.org/ofl-faq/).
