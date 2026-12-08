"""Encrypt external connection credentials before database persistence."""

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr


class CredentialCipher:
    """Encrypt and decrypt UTF-8 credentials with the configured Fernet key."""

    def __init__(self, key: SecretStr):
        self._fernet = Fernet(key.get_secret_value().encode())

    def encrypt(self, credential: SecretStr) -> bytes:
        """Return authenticated ciphertext suitable for a PostgreSQL bytea column."""
        return self._fernet.encrypt(credential.get_secret_value().encode())

    def decrypt(self, ciphertext: bytes) -> SecretStr:
        """Return a masked credential or raise a sanitized error."""
        try:
            return SecretStr(self._fernet.decrypt(ciphertext).decode())
        except InvalidToken:
            raise ValueError("Stored credentials could not be decrypted") from None
