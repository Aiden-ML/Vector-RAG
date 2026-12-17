# Third-party Notices

[简体中文](third-party.md) · **English**

The Vector RAG web workspace and gateway are modified from LibreChat. The upstream copyright notice and [MIT License](../frontend/LICENSE) remain with the frontend source.

The backend uses Agno for Agent execution loops and Haystack for in-process document splitting, embedding, Qdrant writing and retrieval, prompt rendering, model-based sorting and chat generation. CocoIndex and Tree-sitter handle code splitting and AST locations, dlt extracts database increments, and Ragas supplies evaluation sample schemas. Vector owns tenant boundaries, graph traversal, two-phase publication, citation verification, SQL policy and evaluation workflows. See the [backend architecture](../backend/docs/ARCHITECTURE.en.md) for module entry points.

## Phoenix-based evaluation service

The [Vector RAG Phoenix evaluation service](../backend/phoenix-evaluation) extends Arize Phoenix 23.0.0 with Vector's delegated model routing. The upstream baseline is [commit `c6430a4`](https://github.com/Arize-ai/phoenix/tree/c6430a4c5c862c5d5e2813394c3dce1c2c90ecaa). The source ships with the [Elastic License 2.0](../backend/phoenix-evaluation/LICENSE) and [IP notices](../backend/phoenix-evaluation/IP_NOTICE). Compose starts the customized service. [Web](../frontend/api/server/index.js) · [EvalHub](../frontend/client/src/components/EvalHub/) · [Vector Assistant](../backend/phoenix-evaluation/src/phoenix/server/vector_assistant.py)

Langfuse is an optional external destination for operational run metrics. Exact versions for all remaining Python and Node packages are recorded in `backend/uv.lock` and `frontend/package-lock.json`.

## Bundled web fonts

| Family | Interface role | License notice |
| --- | --- | --- |
| Inter | Primary UI and sign-in typography | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inter-OFL.txt) |
| Roboto Mono | Default monospace code and trace text | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/roboto-mono-OFL.txt) |
| Inconsolata | Optional theme monospace font | [SIL OFL 1.1](../frontend/packages/client/src/theme/fonts/inconsolata-OFL.txt) |

SIL OFL 1.1 permits commercial use and redistribution when the license notices remain bundled with the font files. Fallback system font names reference fonts installed on the client device. See the [SIL Open Font License FAQ](https://openfontlicense.org/ofl-faq/) for details.

Optional local fact verification supports both general-purpose multilingual 3-class NLI models (such as [mDeBERTa-v3-base-xnli-multilingual-nli-2mil7](https://huggingface.co/MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7) under the MIT License) and [MultiVerS](https://github.com/dwadden/multivers) Longformer joint checkpoints. Model weights are not bundled with this repository; review the applicable model and dataset licenses before deployment.
