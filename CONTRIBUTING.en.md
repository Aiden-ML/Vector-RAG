# Contributing to Vector RAG

[简体中文](CONTRIBUTING.md) · **English**

1. Search [Issues](https://github.com/Aiden-ML/Vector-RAG/issues) before opening a new report. Include the version or commit, reproduction steps, expected behavior, and actual behavior. See the [security policy](SECURITY.en.md) for private vulnerability reports.
2. Start a focused branch from `dev`. Follow the surrounding code style and update both language versions of any affected Vector RAG documentation.
3. Run the relevant checks from the [test catalog](tests/README.en.md). Use disposable demo data and remove credentials and personal information from any logs you share.
4. Open a pull request against `dev`. Describe the change and what you verified. The maintainer integrates releases into `main`.

Use Simplified Chinese for comments and docstrings in Vector-owned source. Explain ownership checks, retry behavior, and side effects where they occur. Follow the existing language conventions for identifiers. Use the destination's name in provider adapters when it identifies a real dependency. Document public routes, configuration keys, and stored field names exactly as they work.
