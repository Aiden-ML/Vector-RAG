"""Vector data platform."""

import os

# Prevent Haystack from attempting telemetry writes to ~/.haystack in read-only/non-root containers.
os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "False")
