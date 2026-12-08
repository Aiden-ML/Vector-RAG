"""Stable business errors for HTTP responses and worker state."""


class VectorError(Exception):
    """Carry a public error code and a safe message."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def not_found() -> VectorError:
    """Return the same error for missing assets and assets owned by another user."""
    return VectorError("not_found", "Asset not found", 404)
