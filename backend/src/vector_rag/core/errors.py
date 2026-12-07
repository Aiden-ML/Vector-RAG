"""定义 HTTP 响应和后台任务状态使用的稳定业务错误。"""


class VectorError(Exception):
    """保存公开错误码和可以直接返回的错误说明。"""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def not_found() -> VectorError:
    """对不存在或属于其他账户的资源返回同一种错误。"""
    return VectorError("not_found", "Asset not found", 404)
