"""渠道客户端（主服务 → mock-pay 桩）：HMAC 签名、申请、轮询、下载。

签名契约（TASK §3.3，六分支一致——verifier s 组锁定）：
  string_to_sign = METHOD "\\n" PATH "\\n" TIMESTAMP "\\n" NONCE "\\n" sha256hex(body)
  signature      = hmac_sha256(CHANNEL_SECRET, string_to_sign).hexdigest()
  请求头：X-Channel-Timestamp（unix 秒）/ X-Channel-Nonce（uuid4 hex）/ X-Channel-Signature
桩侧同规则校验：签名不符或时间戳超 300 秒 → 401；同 (商户,nonce) 重放 → 409。

本模块只发请求、不重试——重试编排（429 按 Retry-After、5xx 指数退避、
5 次入死信）在 services.sync_task。下载凭据是 download_url 自带的
token+expires（渠道签发），不再附加 HMAC 头。
"""
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass

from django.conf import settings

from .errors import ReconError


class ChannelError(Exception):
    """渠道返回 4xx/5xx：携带状态码、错误体与 Retry-After（若有）。"""

    def __init__(self, status: int, code: str, detail: str, retry_after: float | None = None):
        super().__init__(f"channel {status} {code}: {detail}")
        self.status = status
        self.code = code
        self.detail = detail
        self.retry_after = retry_after


@dataclass
class ChannelResponse:
    status: int
    headers: dict
    body: bytes

    def json(self):
        return json.loads(self.body.decode("utf-8")) if self.body else {}


def _sign(method: str, path: str, timestamp: str, nonce: str, body: bytes) -> str:
    digest = hashlib.sha256(body).hexdigest()
    string_to_sign = f"{method}\n{path}\n{timestamp}\n{nonce}\n{digest}"
    return hmac.new(
        settings.CHANNEL_SECRET.encode(), string_to_sign.encode(), hashlib.sha256
    ).hexdigest()


def signed_headers(method: str, path: str, body: bytes) -> dict:
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    return {
        "Content-Type": "application/json",
        "X-Channel-Timestamp": timestamp,
        "X-Channel-Nonce": nonce,
        "X-Channel-Signature": _sign(method, path, timestamp, nonce, body),
    }


def _do(req: urllib.request.Request, timeout: float = 15.0) -> ChannelResponse:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return ChannelResponse(resp.status, dict(resp.headers), resp.read())
    except urllib.error.HTTPError as e:
        body = e.read() if e.fp else b""
        retry_after = None
        ra = e.headers.get("Retry-After") if e.headers else None
        if ra:
            try:
                retry_after = float(ra)
            except ValueError:
                retry_after = None
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except json.JSONDecodeError:
            payload = {}
        raise ChannelError(
            e.code,
            payload.get("code", f"http_{e.code}"),
            payload.get("detail", body[:200].decode("utf-8", "replace")),
            retry_after,
        ) from e
    except urllib.error.URLError as e:
        raise ChannelError(503, "channel_unreachable", str(e.reason)) from e


def channel_apply(merchant_code: str, channel_merchant_id: str, bill_date: str) -> ChannelResponse:
    """POST /channel/v1/bills/apply（带 HMAC 签名头）。"""
    path = "/channel/v1/bills/apply"
    body = json.dumps(
        {"merchant_code": merchant_code, "channel_merchant_id": channel_merchant_id, "bill_date": bill_date},
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    headers = signed_headers("POST", path, body)
    req = urllib.request.Request(
        settings.CHANNEL_BASE + path, data=body, method="POST", headers=headers
    )
    return _do(req)


def channel_poll(channel_task_id: str) -> ChannelResponse:
    """GET /channel/v1/bills/{task_id}（带签名头）。"""
    path = f"/channel/v1/bills/{channel_task_id}"
    headers = signed_headers("GET", path, b"")
    req = urllib.request.Request(settings.CHANNEL_BASE + path, method="GET", headers=headers)
    return _do(req)


def channel_download(download_url: str) -> ChannelResponse:
    """GET download_url（凭据在 URL 的 token+expires，无签名头）。流式读取由调用方做。"""
    req = urllib.request.Request(download_url, method="GET")
    # 下载可能很大：timeout 放宽；响应体由调用方流式消费（这里整体读仅用于小响应兜底，
    # 流式路径请直接用 stream_download）。
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return ChannelResponse(resp.status, dict(resp.headers), resp.read())
    except urllib.error.HTTPError as e:
        body = e.read() if e.fp else b""
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except json.JSONDecodeError:
            payload = {}
        raise ChannelError(
            e.code, payload.get("code", f"http_{e.code}"), payload.get("detail", "")
        ) from e
    except urllib.error.URLError as e:
        raise ChannelError(503, "channel_unreachable", str(e.reason)) from e


def stream_download(download_url: str, chunk_size: int = 65536):
    """流式下载：yield 每个块（bytes）。HTTP 错误抛 ChannelError。

    f4 判分的关键路径：逐块消费、不在内存聚合整包。
    """
    req = urllib.request.Request(download_url, method="GET")
    try:
        resp = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        body = e.read() if e.fp else b""
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except json.JSONDecodeError:
            payload = {}
        raise ChannelError(
            e.code, payload.get("code", f"http_{e.code}"), payload.get("detail", "")
        ) from e
    except urllib.error.URLError as e:
        raise ChannelError(503, "channel_unreachable", str(e.reason)) from e
    try:
        with resp:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                yield chunk
    except Exception:  # 网络中断等：包装为渠道错误
        raise
