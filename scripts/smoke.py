# -*- coding: utf-8 -*-
"""冒烟：apply → poll → import 全链路（开发自查用，不入库判分）。"""
import hashlib
import json
import sys
import urllib.request

APP = "http://127.0.0.1:8215"
SEED = 20261227


def token(code):
    return hashlib.sha256(f"{SEED}|{code}".encode()).hexdigest()[:32]


def call(method, path, code="m01", body=None):
    req = urllib.request.Request(APP + path, method=method)
    req.add_header("Authorization", f"Bearer {token(code)}")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data, timeout=60) as r:
            return r.status, json.loads(r.read().decode() or "{}"), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw or "{}"), dict(e.headers)
        except json.JSONDecodeError:
            return e.code, {"raw": raw[:200]}, dict(e.headers)


def main():
    print("healthz:", call("GET", "/api/healthz"))
    st, body, hd = call("POST", "/api/bills/apply", body={"bill_date": "2026-12-28"})
    print("apply:", st, body, "Retry-After:", hd.get("Retry-After"))
    task_id = body.get("task_id")
    st, body, hd = call("GET", f"/api/bills/{task_id}")
    print("poll:", st, {k: body.get(k) for k in ("status", "md5", "row_count", "expires_at")})
    download_url = body.get("download_url")
    st, body, hd = call("POST", f"/api/bills/{task_id}/import", body={"download_url": download_url})
    print("import:", st, body)
    # 幂等：再导入一次
    st, body2, hd = call("POST", f"/api/bills/{task_id}/import", body={"download_url": download_url})
    print("import#2:", st, body2)


if __name__ == "__main__":
    main()
