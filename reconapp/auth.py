"""商户令牌认证（合成凭证，TASK §3.2）。

token = sha256hex(SEED + "|" + merchant_code).hex[:32]，
请求头 Authorization: Bearer <token>。SEED 缺省 20261227（与 seed_demo 同源）。
缺失/无效 → 401 {"code": "unauthenticated"}。
"""
import hashlib
import os

from .errors import ReconError

SEED = int(os.environ.get("BILLRECON_SEED", "20261227"))


def merchant_token(merchant_code: str, seed: int | None = None) -> str:
    s = seed if seed is not None else SEED
    return hashlib.sha256(f"{s}|{merchant_code}".encode()).hexdigest()[:32]


def authenticate_bearer(header_value: str | None):
    """解析 Bearer 头并回查商户；失败抛 401 ReconError。"""
    if not header_value or not header_value.startswith("Bearer "):
        raise ReconError(401, "unauthenticated", "缺少或非法的 Authorization 头")
    token = header_value[len("Bearer ") :].strip()
    if not token:
        raise ReconError(401, "unauthenticated", "空令牌")
    from .models import Merchant

    # 令牌是商户码的确定性哈希：反查即比对全部商户的令牌（商户量级小，可接受）。
    for m in Merchant.objects.all():
        if merchant_token(m.code) == token:
            return m
    raise ReconError(401, "unauthenticated", "令牌无效")
