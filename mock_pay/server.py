"""mock-pay 渠道桩（端口 9802，纯 stdlib）：模拟支付渠道的账单申请/轮询/下载。

本地渠道桩。契约与主服务 channel.py 对齐（TASK §3.3）：
  - 签名：string_to_sign = METHOD\\nPATH\\nTIMESTAMP\\nNONCE\\nsha256hex(body)，
    HMAC-SHA256（共享密钥 CHANNEL_SECRET）；签名不符或时间戳超 300 秒 → 401；
  - 防重放：同 (商户, nonce) 第二次 → 409；
  - 申请幂等：同 (商户, 账期) 返回同一 task_id（渠道侧至多一份账单）；
  - 轮询：generating → 202 + Retry-After；ready → 200 + download_url/expires_in/md5/row_count；
  - 下载：校验 URL 的 expires（过期 → 403 channel_link_expired）与 token 签名，
    返回 gzip JSONL 流；MD5 = 解压后明文字节的 MD5（32 hex）。

故障注入控制面（联调测试用，TASK §3.3）：
  POST /channel/__inject  {"mode": "429"|"500"|"bad_md5"|"count_mismatch"|"slow_generate"|"custom_rows"|"big_file",
                           "times": n, "rows": [...], "target": "poll"|"download"|"both"}
  POST /channel/__clock   {"offset": 秒}      —— 拨动桩时钟（测链接 300 秒过期）
  POST /channel/__reset   {}                  —— 清空任务/注入/时钟/签名日志
  GET  /channel/__diag/siglog                 —— 签名校验日志（s 组判分锚）
  GET  /channel/__diag/state                  —— 当前注入与时钟状态

账单文件内容确定性：默认行由 (商户, 账期) 的 sha256 派生；custom_rows/big_file
由注入方完全指定。生成结果按 task_id 缓存（big_file 50 万行只造一次）。
"""
import gzip
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

CHANNEL_SECRET = os.environ.get(
    "BILLRECON_CHANNEL_SECRET", "ch-synthetic-shared-key-20261227"
)
PORT = 9802
LINK_TTL = 300
TS_WINDOW = 300

# RLock：_handle_apply 持锁期间会调 _build_file（内部再取锁），非重入锁会死锁。
_lock = threading.RLock()
_state = {
    "tasks": {},          # task_id -> dict(merchant_code, bill_date, status, rows, file_bytes, md5, row_count, created, polls)
    "by_merchant_date": {},  # (merchant_code, bill_date) -> task_id（渠道侧申请幂等）
    "nonces": {},         # (merchant_code, nonce) -> first_seen_ts
    "inject": None,       # dict(mode, times, rows, target)
    "clock_offset": 0.0,
    "siglog": [],         # list of dict(path, ts, nonce, sig_ok, reason)
    "file_cache": {},     # task_id -> bytes（gzip 文件，big_file 复用）
}


def now():
    return time.time() + _state["clock_offset"]


def _sha256hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


# ---------------------------------------------------------------------------
# 账单文件生成（确定性）
# ---------------------------------------------------------------------------

def _default_rows(merchant_code: str, bill_date: str):
    """默认明细行：由 (商户, 账期) sha256 派生，20–199 行。"""
    seed_hash = _sha256hex(f"rows|{merchant_code}|{bill_date}")
    n = 20 + (int(seed_hash[:8], 16) % 180)
    rows = []
    for seq in range(1, n + 1):
        h = _sha256hex(f"row|{merchant_code}|{bill_date}|{seq}")
        amount = 100 + (int(h[:8], 16) % 499901)  # 1.00 .. 5000.00 元（分）
        rows.append(
            {
                "order_no": f"{merchant_code}-{bill_date.replace('-', '')}-{seq:05d}",
                "amount_cents": amount,
                "fee_cents": (amount * 6) // 1000,
                "status": "success",
            }
        )
    return rows


def _big_rows(count=500000):
    """50 万行大账单：明文约 42MB（每行约 83 字节）、gzip 约 5.3MB。

    行数契约是 total_rows=500000；整包驻留全部明文会显著抬高内存峰值，
    逐行流式解析则只保留块缓冲与单行缓冲。
    """
    rows = []
    for seq in range(1, count + 1):
        amount = 100 + (seq * 7919) % 499901
        rows.append(
            {
                "order_no": f"big-{seq:06d}",
                "amount_cents": amount,
                "fee_cents": (amount * 6) // 1000,
                "status": "success",
            }
        )
    return rows


def _build_file(task_id: str, rows):
    """rows → (gzip bytes, md5 of plaintext, row_count)。按 task_id 缓存。"""
    with _lock:
        cached = _state["file_cache"].get(task_id)
        if cached is not None:
            return cached
    plaintext = "".join(
        json.dumps(r, separators=(",", ":"), sort_keys=True) + "\n" for r in rows
    ).encode("utf-8")
    md5 = hashlib.md5(plaintext).hexdigest()
    file_bytes = gzip.compress(plaintext, compresslevel=6)
    result = (file_bytes, md5, len(rows))
    with _lock:
        _state["file_cache"][task_id] = result
    return result


# ---------------------------------------------------------------------------
# 签名校验（与主服务 channel.py 同规则）
# ---------------------------------------------------------------------------

def _verify_signature(headers, method, path, body: bytes):
    ts = headers.get("X-Channel-Timestamp")
    nonce = headers.get("X-Channel-Nonce")
    sig = headers.get("X-Channel-Signature")
    if not ts or not nonce or not sig:
        return False, "missing signature headers"
    try:
        ts_int = int(ts)
    except ValueError:
        return False, "bad timestamp"
    if abs(now() - ts_int) > TS_WINDOW:
        return False, "timestamp outside window"
    digest = hashlib.sha256(body).hexdigest()
    string_to_sign = f"{method}\n{path}\n{ts}\n{nonce}\n{digest}"
    expected = hmac.new(CHANNEL_SECRET.encode(), string_to_sign.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return False, "signature mismatch"
    return True, "ok"


def _log_sig(path, headers, ok, reason):
    with _lock:
        _state["siglog"].append(
            {
                "path": path,
                "ts": headers.get("X-Channel-Timestamp"),
                "nonce": headers.get("X-Channel-Nonce"),
                "sig_ok": ok,
                "reason": reason,
            }
        )
        if len(_state["siglog"]) > 500:
            del _state["siglog"][:-500]


# ---------------------------------------------------------------------------
# HTTP 处理
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静默
        pass

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _send_json(self, status, obj, extra_headers=None):
        body = json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_gzip(self, data: bytes, extra_headers=None):
        self.send_response(200)
        self.send_header("Content-Type", "application/gzip")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    # ---- 路由 ----

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = self._read_body()

        if path == "/channel/__inject":
            return self._handle_inject(body)
        if path == "/channel/__clock":
            return self._handle_clock(body)
        if path == "/channel/__reset":
            return self._handle_reset()
        if path == "/channel/v1/bills/apply":
            return self._handle_apply(body)
        self._send_json(404, {"code": "not_found", "detail": path})

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/channel/__diag/siglog":
            with _lock:
                return self._send_json(200, {"siglog": list(_state["siglog"])})
        if path == "/channel/__diag/state":
            with _lock:
                return self._send_json(
                    200,
                    {
                        "clock_offset": _state["clock_offset"],
                        "inject": _state["inject"],
                        "tasks": len(_state["tasks"]),
                    },
                )
        m = re.fullmatch(r"/channel/v1/bills/([0-9a-f]{32})", path)
        if m:
            return self._handle_poll(m.group(1))
        m = re.fullmatch(r"/channel/v1/bills/file/([0-9a-f]{32})", path)
        if m:
            return self._handle_download(m.group(1), parse_qs(parsed.query))
        self._send_json(404, {"code": "not_found", "detail": path})

    # ---- 渠道业务 ----

    def _handle_apply(self, body: bytes):
        path = "/channel/v1/bills/apply"
        ok, reason = _verify_signature(self.headers, "POST", path, body)
        _log_sig(path, self.headers, ok, reason)
        if not ok:
            return self._send_json(401, {"code": "signature_invalid", "detail": reason})
        try:
            payload = json.loads(body.decode())
        except json.JSONDecodeError:
            return self._send_json(400, {"code": "bad_body", "detail": "invalid json"})
        merchant_code = payload.get("merchant_code", "")
        bill_date = payload.get("bill_date", "")
        nonce = self.headers.get("X-Channel-Nonce", "")

        with _lock:
            # 防重放：同 (商户, nonce) 第二次 → 409
            key = (merchant_code, nonce)
            if key in _state["nonces"]:
                return self._send_json(409, {"code": "replay_detected", "detail": "nonce replayed"})
            _state["nonces"][key] = now()
            # 申请幂等：同 (商户, 账期) → 同一 task_id
            existing = _state["by_merchant_date"].get((merchant_code, bill_date))
            if existing:
                task = _state["tasks"][existing]
                task_id = existing
                idempotent = True
            else:
                task_id = _sha256hex(f"chtask|{merchant_code}|{bill_date}|{uuid.uuid4().hex}")[:32]
                rows = _default_rows(merchant_code, bill_date)
                file_bytes, md5, row_count = _build_file(task_id, rows)
                _state["tasks"][task_id] = {
                    "merchant_code": merchant_code,
                    "bill_date": bill_date,
                    "status": "ready",
                    "file_bytes": file_bytes,
                    "md5": md5,
                    "row_count": row_count,
                    "created": now(),
                    "polls": 0,
                }
                _state["by_merchant_date"][(merchant_code, bill_date)] = task_id
                idempotent = False

        task = _state["tasks"][task_id]
        # slow_generate 注入：首次 poll 前状态保持 generating
        with _lock:
            inj = _state["inject"]
            if inj and inj.get("mode") == "slow_generate" and inj.get("times", 0) > 0:
                task["status"] = "generating"
        if task["status"] == "generating":
            return self._send_json(
                202,
                {"task_id": task_id, "status": "generating", "retry_after": 1, "idempotent": idempotent},
                {"Retry-After": "1"},
            )
        return self._send_json(
            200,
            {"task_id": task_id, "status": "ready", "idempotent": idempotent},
        )

    def _handle_poll(self, task_id: str):
        path = f"/channel/v1/bills/{task_id}"
        ok, reason = _verify_signature(self.headers, "GET", path, b"")
        _log_sig(path, self.headers, ok, reason)
        if not ok:
            return self._send_json(401, {"code": "signature_invalid", "detail": reason})
        with _lock:
            task = _state["tasks"].get(task_id)
            if task is None:
                return self._send_json(404, {"code": "task_not_found", "detail": task_id})
            # 429/500 注入（poll 面）
            inj = _state["inject"]
            if inj and inj.get("mode") in ("429", "500") and inj.get("target", "both") in ("poll", "both"):
                if inj.get("times", 0) > 0:
                    inj["times"] -= 1
                    if inj["mode"] == "429":
                        return self._send_json(
                            429, {"code": "rate_limited", "detail": "too many requests"},
                            {"Retry-After": "1"},
                        )
                    return self._send_json(500, {"code": "channel_error", "detail": "internal"})
            # slow_generate：首次 poll 返回 generating，之后 ready
            if task["status"] == "generating":
                task["status"] = "ready"
                task["polls"] += 1
                return self._send_json(
                    202,
                    {"task_id": task_id, "status": "generating", "retry_after": 1},
                    {"Retry-After": "1"},
                )
            task["polls"] += 1
            # ready 响应：md5/row_count 可被注入污染
            md5 = task["md5"]
            row_count = task["row_count"]
            inj = _state["inject"]
            if inj and inj.get("mode") == "bad_md5":
                md5 = "0" * 32
            if inj and inj.get("mode") == "count_mismatch":
                row_count = row_count + 1
            expires = int(now()) + LINK_TTL
            token = hmac.new(
                CHANNEL_SECRET.encode(), f"{task_id}|{expires}".encode(), hashlib.sha256
            ).hexdigest()
            download_url = (
                f"http://127.0.0.1:{self.server.server_address[1]}/channel/v1/bills/file/{task_id}"
                f"?expires={expires}&token={token}"
            )
        return self._send_json(
            200,
            {
                "task_id": task_id,
                "status": "ready",
                "download_url": download_url,
                "expires_in": LINK_TTL,
                "md5": md5,
                "row_count": row_count,
            },
        )

    def _handle_download(self, task_id: str, query):
        with _lock:
            task = _state["tasks"].get(task_id)
            if task is None:
                return self._send_json(404, {"code": "task_not_found", "detail": task_id})
            # 429/500 注入（download 面）
            inj = _state["inject"]
            if inj and inj.get("mode") in ("429", "500") and inj.get("target", "both") in ("download", "both"):
                if inj.get("times", 0) > 0:
                    inj["times"] -= 1
                    if inj["mode"] == "429":
                        return self._send_json(
                            429, {"code": "rate_limited", "detail": "too many requests"},
                            {"Retry-After": "1"},
                        )
                    return self._send_json(500, {"code": "channel_error", "detail": "internal"})
            # 过期校验：expires < now → 403
            try:
                expires = int(query.get("expires", ["0"])[0])
            except ValueError:
                return self._send_json(403, {"code": "channel_link_expired", "detail": "bad expires"})
            if expires < now():
                return self._send_json(403, {"code": "channel_link_expired", "detail": "link expired"})
            # token 校验
            token = query.get("token", [""])[0]
            expected = hmac.new(
                CHANNEL_SECRET.encode(), f"{task_id}|{expires}".encode(), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(expected, token):
                return self._send_json(401, {"code": "token_invalid", "detail": "bad token"})
            file_bytes = task["file_bytes"]
        self._send_gzip(file_bytes)

    # ---- 控制面 ----

    def _handle_inject(self, body: bytes):
        try:
            payload = json.loads(body.decode())
        except json.JSONDecodeError:
            return self._send_json(400, {"code": "bad_body", "detail": "invalid json"})
        mode = payload.get("mode")
        allowed = {"429", "500", "bad_md5", "count_mismatch", "slow_generate", "custom_rows", "big_file"}
        if mode not in allowed:
            return self._send_json(422, {"code": "bad_mode", "detail": mode})
        with _lock:
            _state["inject"] = {
                "mode": mode,
                "times": payload.get("times", 1),
                "rows": payload.get("rows"),
                "target": payload.get("target", "both"),
            }
            # custom_rows / big_file：改写当前商户×账期的账单文件
            if mode in ("custom_rows", "big_file"):
                merchant_code = payload.get("merchant_code")
                bill_date = payload.get("bill_date")
                task_id = _state["by_merchant_date"].get((merchant_code, bill_date))
                if task_id is None:
                    # 预建任务（verifier 可先 apply 再注入，或直接指定）
                    task_id = _sha256hex(f"chtask|{merchant_code}|{bill_date}|inject")[:32]
                    _state["tasks"][task_id] = {
                        "merchant_code": merchant_code,
                        "bill_date": bill_date,
                        "status": "ready",
                        "file_bytes": b"",
                        "md5": "",
                        "row_count": 0,
                        "created": now(),
                        "polls": 0,
                    }
                    _state["by_merchant_date"][(merchant_code, bill_date)] = task_id
                rows = _big_rows() if mode == "big_file" else payload.get("rows", [])
                file_bytes, md5, row_count = _build_file(task_id + "|inj", rows)
                task = _state["tasks"][task_id]
                task["file_bytes"] = file_bytes
                task["md5"] = md5
                task["row_count"] = row_count
                task["status"] = "ready"
                _state["file_cache"].pop(task_id + "|inj", None)  # 缓存键带 inj 后缀，单独释放
        return self._send_json(200, {"code": "ok", "mode": mode})

    def _handle_clock(self, body: bytes):
        try:
            payload = json.loads(body.decode())
            offset = float(payload.get("offset", 0))
        except (json.JSONDecodeError, ValueError, TypeError):
            return self._send_json(400, {"code": "bad_body", "detail": "invalid json"})
        with _lock:
            _state["clock_offset"] = offset
        return self._send_json(200, {"code": "ok", "clock_offset": offset})

    def _handle_reset(self):
        with _lock:
            _state["tasks"].clear()
            _state["by_merchant_date"].clear()
            _state["nonces"].clear()
            _state["inject"] = None
            _state["clock_offset"] = 0.0
            _state["siglog"].clear()
            _state["file_cache"].clear()
        return self._send_json(200, {"code": "ok"})


def serve(port=PORT):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print(f"[mock-pay] listening on 127.0.0.1:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    import sys

    p = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    serve(p)
