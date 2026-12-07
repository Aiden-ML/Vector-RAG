"""外部连接的凭据加密后再保存到数据库。"""

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr


class CredentialCipher:
    """使用配置的 Fernet 密钥加密和解密 UTF-8 凭据。"""

    def __init__(self, key: SecretStr):
        self._fernet = Fernet(key.get_secret_value().encode())

    def encrypt(self, credential: SecretStr) -> bytes:
        """返回可保存在 PostgreSQL bytea 字段中的带认证密文。"""
        return self._fernet.encrypt(credential.get_secret_value().encode())

    def decrypt(self, ciphertext: bytes) -> SecretStr:
        """返回受保护的凭据。解密失败时抛出已脱敏的错误。"""
        try:
            return SecretStr(self._fernet.decrypt(ciphertext).decode())
        except InvalidToken:
            raise ValueError("Stored credentials could not be decrypted") from None
