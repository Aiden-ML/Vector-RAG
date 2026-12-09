# Security & Compliance Policy

## Credential Redaction Rule

All uploaded documents MUST pass through the Vector cleaning pipeline before chunking or embedding.
Private keys and bearer tokens are scrubbed before any text reaches the embedding API or Qdrant.

Example test material that MUST be redacted automatically:

-----BEGIN PRIVATE KEY-----
MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDemoLeakTest99
VectorDemoSecretKeyNeverAllowedInQdrantOrEmbeddings1234567890ABCD
-----END PRIVATE KEY-----

## Audit & Compliance Requirements

- Production deployments enforce HS256 JWT authentication (`iss`, `aud`, `exp`, `sub`) and disable `X-User-ID`.
- External database credentials are encrypted at rest with Fernet and never returned by any GET API.
- Read-only SQL queries are AST-validated by SQLGlot; `DROP`, `DELETE`, `UPDATE`, `INSERT`, `UNION`, and unwhitelisted tables are rejected and audited.
