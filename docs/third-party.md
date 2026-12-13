# Third-party notices

English · [简体中文](third-party.zh-CN.md)

The web app is based on LibreChat. Its [license](../frontend/LICENSE) remains in the source tree.

## Evaluation service

Vector RAG's evaluation platform is built on Arize Phoenix. See the [Phoenix license](https://github.com/Arize-ai/phoenix/blob/main/LICENSE) for its terms. For a host installation, install `arize-phoenix==23.0.0` in the evaluation service's Python environment.

Langfuse is an optional destination for external metrics. The Python and Node lock files identify the other dependencies and their installed versions.

## Bundled web fonts

| Family | Use | Notice |
| --- | --- | --- |
| Inter | General interface and login | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inter-OFL.txt) |
| Roboto Mono | Default monospace text | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/roboto-mono-OFL.txt) |
| Inconsolata | Optional ClickHouse-derived theme | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inconsolata-OFL.txt) |

These notices permit commercial use and redistribution under the OFL terms. Keep the notices with the font files. System font names in fallback stacks refer to fonts installed on the user's device. For terms, see the [SIL Open Font License FAQ](https://openfontlicense.org/ofl-faq/).
