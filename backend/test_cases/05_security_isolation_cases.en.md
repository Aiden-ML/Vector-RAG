# Security and isolation test cases

English · [简体中文](05_security_isolation_cases.md)

| Case | Priority | Scenario | Procedure | Expected result | Automated coverage |
| --- | --- | --- | --- | --- | --- |
| `TC-SEC-001` | P0 | Production configuration | Initialize production with a debug header enabled or without a signing key. | Startup rejects either configuration. | `test_contracts.py::test_production_refuses_debug_or_missing_signing_secret` |
| `TC-SEC-002` | P0 | Production issuer and debug-header validation | Send protected requests with an invalid issuer, only the `X-User-ID` header, or a valid signed Bearer token. | The first two return HTTP 401. A valid Bearer JWT succeeds. | `test_contracts.py::test_production_jwt_rejects_bad_issuer_and_debug_header` |
| `TC-SEC-003` | P1 | Chunked body limit | Send a chunked request above the configured limit without Content-Length. | The request is rejected with HTTP 413 when it exceeds the limit. | `test_contracts.py::test_request_limit_applies_to_chunked_bodies` |
| `TC-SEC-004` | P1 | Liveness and readiness | Call health routes with Qdrant unavailable. | Liveness returns HTTP 200 and readiness returns HTTP 503. | `test_contracts.py::test_health_separates_liveness_from_qdrant_readiness` |
| `TC-SEC-005` | P1 | Metrics authentication | Try the metrics endpoint with no token, an invalid token and a valid token. | Only the valid token returns metrics. No user ID labels are emitted. | `test_release_gaps.py::test_optional_page_totals_and_authenticated_metrics` |
| `TC-SEC-006` | P0 | Credential storage | Create an external database connection and inspect stored values and public GET responses. | PostgreSQL stores Fernet ciphertext and API reads omit credentials. | `test_database.py::test_external_end_to_end` |
| `TC-SEC-007` | P0 | Historical remediation | Run the index remediation dry run and apply it to a fixture with a historical key marker. | Only affected versions are quarantined, hidden and queued for vector cleanup. | `test_release_gaps.py::test_historical_key_remediation_quarantines_and_erases_only_affected_version` |
| `TC-SEC-008` | P0 | Evaluation callback authorization | Submit a gate callback with missing, incorrect and valid evaluation credentials. | Invalid requests are rejected. Authorized requests queue publication or cleanup based on the result. | `test_release_gaps.py::test_evaluation_gate_allows_and_rejects_before_activation` |
| `TC-SEC-009` | P0 | Cross-account isolation | Attempt to list or directly read another test account's data, workspace, Agent and evaluation resources. | Lists remain empty and direct reads return HTTP 404. | `test_end_to_end_demo_and_gaps.py::test_full_four_pillar_cross_user_isolation` |
| `TC-SEC-010` | P0 | Workspace restrictions | Run the built-in invalid-path and ownership tests against the file routes. | Artifact access stays in the owner's workspace and invalid paths return HTTP 422. | `test_end_to_end_demo_and_gaps.py::test_workspace_path_traversal_and_isolation` |
