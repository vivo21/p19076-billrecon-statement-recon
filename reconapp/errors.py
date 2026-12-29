"""统一错误体契约：{"code", "detail"}（TASK §3.7）。

DRF EXCEPTION_HANDLER 归一所有异常——视图必须用 DRF APIView 而非 django View，
否则 ReconError 变未捕获 500、错误码契约全破（p18718 同款教训）。
"""
from rest_framework.response import Response
from rest_framework.views import exception_handler as _drf_exception_handler


class ReconError(Exception):
    """业务错误：携带 HTTP 状态码与契约错误码。"""

    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


def drf_exception_handler(exc, context):
    if isinstance(exc, ReconError):
        return Response({"code": exc.code, "detail": exc.detail}, status=exc.status)
    return _drf_exception_handler(exc, context)
