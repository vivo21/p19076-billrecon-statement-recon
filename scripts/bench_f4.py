"""f4 重型导入分段计时（开发用，不进交付判分）。

把 import_task 的三段拆开单独计时：下载 / 解析+建对象 / bulk_create 落库，
用于判断 BULK_BATCH 取值对 50 万行导入耗时的影响。用法：
  先起桩：.venv/Scripts/python.exe -m mock_pay 9802
  再跑：  .venv/Scripts/python.exe scripts/bench_f4.py
"""
import gzip
import hashlib
import json
import os
import sys
import time
import tracemalloc
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "billrecon.settings")
os.environ.setdefault("BILLRECON_DB_PASSWORD", "clawhunt123")
import django  # noqa: E402

django.setup()

from django.db import transaction  # noqa: E402

from reconapp import services  # noqa: E402
from reconapp.models import BillLine, BillTask, ImportBatch, Merchant  # noqa: E402

STUB = "http://127.0.0.1:9802"


def ctl(path, body):
    req = urllib.request.Request(
        STUB + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.status


def bench(merchant_code, bill_date, bulk_batch):
    services.BULK_BATCH = bulk_batch
    merchant = Merchant.objects.get(code=merchant_code)
    ctl(
        "/channel/__inject",
        {"mode": "big_file", "merchant_code": merchant_code, "bill_date": bill_date},
    )
    t0 = time.perf_counter()
    task = services.apply_bill(merchant, bill_date)
    task = services.poll_task(task)
    t_apply = time.perf_counter() - t0
    assert task.status == BillTask.STATUS_READY, task.status

    # A) 流式下载到临时文件
    t0 = time.perf_counter()
    temp_path, compressed = services._download_to_tempfile(task.download_url)
    t_dl = time.perf_counter() - t0

    # B) 解析 + 建对象（不落库；与 import_task 的差异是对象全量驻留列表）
    md5 = hashlib.md5()
    counter = {"n": 0}
    tracemalloc.start()
    t0 = time.perf_counter()
    objs = []
    n_rows = 0
    for _line_no, row in services._iter_rows(temp_path, md5, counter):
        order_no, amount, fee = services._validate_row(row)
        objs.append(
            BillLine(
                task=task,
                batch=None,
                channel_order_no=order_no,
                amount_cents=amount,
                fee_cents=fee,
                row_status=BillLine.ROW_OK,
            )
        )
        n_rows += 1
    t_parse = time.perf_counter() - t0
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    os.remove(temp_path)

    # C) bulk_create 落库（ignore_conflicts 口径与 import_task 一致）
    t0 = time.perf_counter()
    batch = ImportBatch.objects.create(
        task=task, merchant=merchant, bill_date=task.bill_date,
        status=ImportBatch.STATUS_PARSING,
    )
    for o in objs:
        o.batch = batch
    with transaction.atomic():
        for i in range(0, len(objs), bulk_batch):
            BillLine.objects.bulk_create(
                objs[i : i + bulk_batch], batch_size=bulk_batch, ignore_conflicts=True
            )
    t_db = time.perf_counter() - t0

    total = t_apply + t_dl + t_parse + t_db
    print(
        f"[{merchant_code}@{bill_date} BULK_BATCH={bulk_batch}] rows={n_rows} "
        f"gz={compressed / 1e6:.1f}MB plain={counter['n'] / 1e6:.1f}MB"
    )
    print(
        f"  apply+poll={t_apply:.2f}s download={t_dl:.2f}s "
        f"parse+build={t_parse:.2f}s bulk_create={t_db:.2f}s | total={total:.1f}s"
    )
    print(f"  parse阶段tracemalloc峰值={peak / 1e6:.2f}MB（全量驻留口径，非流式口径）")

    # 清理本基准产物，避免污染后续判分
    BillLine.objects.filter(task=task).delete()
    ImportBatch.objects.filter(task=task).delete()
    task.delete()
    return total


if __name__ == "__main__":
    bench("v-m03", "2026-11-19", 1000)
    bench("v-m03", "2026-11-18", 5000)
