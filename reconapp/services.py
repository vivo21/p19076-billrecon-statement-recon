"""billrecon 核心业务：申请 / 轮询 / 下载导入 / 差错比对 / 重试死信。

接口与行为契约见 TASK.md §3。本文件是初始实现，任务要求补齐其中的联调缺陷；
金额一律以「分」为单位（int），时间戳使用 UTC。
"""
import datetime as dt
import gzip
import hashlib
import json
import time
import uuid
from urllib.parse import urlparse, parse_qs

from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from . import channel
from .errors import ReconError
from .models import (
    BillLine,
    BillTask,
    DeadJob,
    Discrepancy,
    ImportBatch,
    LocalOrder,
    Merchant,
)

# 契约常量（TASK §3）
LINK_TTL_SECONDS = 300          # 下载链接有效期（秒）
MAX_ATTEMPTS = 5                # 渠道交互失败入死信阈值
DATE_FORMAT = "%Y-%m-%d"
MAX_PAST_DAYS = 90              # 账期最多回溯 90 天
CHUNK_SIZE = 65536              # 流式解析块大小（字节）
BULK_BATCH = 1000               # 明细落库批大小（行）


class RetryLater(Exception):
    """渠道 429/5xx：调用方应按 retry_after 秒后重试（sync 抛出）。"""

    def __init__(self, code: str, detail: str, retry_after: float, attempts: int,
                 status_code_name: str, http_status: int):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.retry_after = retry_after
        self.attempts = attempts
        self.status_code_name = status_code_name
        self.http_status = http_status


class DeadLettered(Exception):
    """渠道交互连续失败达 MAX_ATTEMPTS：已落 DeadJob，调用方不应再重试。"""

    def __init__(self, detail: str, job_id: int):
        super().__init__(detail)
        self.detail = detail
        self.job_id = job_id


def find_existing_task(merchant: Merchant, bill_date: dt.date, exclude_id: int | None = None):
    """查 (商户, 账期) 已有任务。当前实现未接入申请流程。"""
    return None


# ---------------------------------------------------------------------------
# 日期校验
# ---------------------------------------------------------------------------

def parse_bill_date(raw) -> dt.date:
    """解析 YYYY-MM-DD；格式非法抛 422 invalid_date。"""
    if not isinstance(raw, str):
        raise ReconError(422, "invalid_date", "bill_date 必须是 YYYY-MM-DD 字符串")
    try:
        return dt.datetime.strptime(raw, DATE_FORMAT).date()
    except ValueError:
        raise ReconError(422, "invalid_date", f"非法日期格式: {raw}") from None


def assert_date_range(bill_date: dt.date):
    """账期范围校验：未来日期与超过 MAX_PAST_DAYS 天 → 422 invalid_date。"""
    today = dt.datetime.now(dt.UTC).date()
    if bill_date > today:
        raise ReconError(422, "invalid_date", f"账期不能是未来日期: {bill_date}")
    if (today - bill_date).days > MAX_PAST_DAYS:
        raise ReconError(422, "invalid_date", f"账期最多回溯 {MAX_PAST_DAYS} 天: {bill_date}")


# ---------------------------------------------------------------------------
# 申请与轮询
# ---------------------------------------------------------------------------

def apply_bill(merchant: Merchant, raw_date) -> BillTask:
    """申请账单：落本地任务并向渠道发起申请。"""
    bill_date = parse_bill_date(raw_date)
    task_id = uuid.uuid4().hex[:32]
    task = BillTask.objects.create(
        merchant=merchant,
        bill_date=bill_date,
        task_id=task_id,
        status=BillTask.STATUS_PENDING,
    )
    try:
        resp = channel.channel_apply(merchant.code, merchant.channel_merchant_id, raw_date)
    except channel.ChannelError as e:
        task.status = BillTask.STATUS_FAILED
        task.save(update_fields=["status", "updated_at"])
        raise ReconError(502, "channel_apply_failed", str(e)) from e
    payload = resp.json()
    task.channel_task_id = payload.get("task_id", "")
    task.status = BillTask.STATUS_GENERATING
    task.save(update_fields=["channel_task_id", "status", "updated_at"])
    return task


def poll_task(task: BillTask) -> BillTask:
    """轮询渠道任务状态并刷新本地。ready 时落 download_url/md5/row_count/过期时间。"""
    if task.status in (BillTask.STATUS_READY, BillTask.STATUS_IMPORTED):
        return task
    if not task.channel_task_id:
        return task
    try:
        resp = channel.channel_poll(task.channel_task_id)
    except channel.ChannelError:
        raise
    payload = resp.json()
    status = payload.get("status")
    if status == "ready":
        task.status = BillTask.STATUS_READY
        task.download_url = payload.get("download_url", "")
        task.md5 = payload.get("md5", "")
        task.row_count = payload.get("row_count")
        expires_in = payload.get("expires_in", LINK_TTL_SECONDS)
        task.url_expires_at = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=expires_in)
    elif status == "generating":
        task.status = BillTask.STATUS_GENERATING
    elif status == "failed":
        task.status = BillTask.STATUS_FAILED
    task.save()
    return task


# ---------------------------------------------------------------------------
# 下载与导入
# ---------------------------------------------------------------------------

def _check_link_expiry(download_url: str):
    """下载链接过期前置校验。"""
    return


def parse_rows_from_stream(chunks):
    """把渠道返回的 gzip JSONL 字节解压并解析成行列表。

    返回 (压缩字节, 明文字节, rows)；MD5 校验口径是解压后的明文字节（TASK §3.2）。
    """
    data = b"".join(chunks)
    plaintext = gzip.decompress(data)
    rows = []
    for line in plaintext.decode("utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return data, plaintext, rows


def import_task(task: BillTask, download_url: str, merchant: Merchant) -> ImportBatch:
    """下载并导入账单。"""
    _check_link_expiry(download_url)

    batch = ImportBatch.objects.create(
        task=task,
        merchant=merchant,
        bill_date=task.bill_date,
        status=ImportBatch.STATUS_PARSING,
    )

    try:
        resp = channel.channel_download(download_url)
    except channel.ChannelError as e:
        batch.status = ImportBatch.STATUS_FAILED
        batch.error = f"download: {e}"
        batch.save()
        raise ReconError(502, "download_failed", str(e)) from e

    if resp.status != 200:
        batch.status = ImportBatch.STATUS_FAILED
        batch.error = f"download http {resp.status}"
        batch.save()
        raise ReconError(502, "download_failed", f"渠道下载返回 {resp.status}")

    # 读取完整响应体后解析。
    chunks = [resp.body]
    data, plaintext, rows = parse_rows_from_stream(chunks)
    batch.parse_mode = "load_all"
    batch.total_bytes_read = len(data)

    md5_actual = hashlib.md5(plaintext).hexdigest()
    expected_count = task.row_count
    if expected_count is not None and len(rows) != expected_count:
        batch.status = ImportBatch.STATUS_FAILED
        batch.count_ok = False
        batch.error = f"count_mismatch: expected {expected_count}, got {len(rows)}"
        batch.save()
        raise ReconError(422, "count_mismatch", f"笔数不符：期望 {expected_count}，实际 {len(rows)}")
    batch.count_ok = True
    batch.total_rows = len(rows)

    # 逐行解析，跳过非法行。
    line_rows = []
    bad_seen = 0
    for r in rows:
        try:
            amount = int(r["amount_cents"])
            fee = int(r.get("fee_cents", 0))
            order_no = str(r["order_no"])
            if amount < 0:
                raise ValueError("negative")
        except (KeyError, ValueError, TypeError):
            bad_seen += 1
            continue
        line_rows.append(
            BillLine(
                task=task,
                batch=batch,
                channel_order_no=order_no,
                amount_cents=amount,
                fee_cents=fee,
                row_status=BillLine.ROW_OK,
            )
        )
    with transaction.atomic():
        BillLine.objects.bulk_create(line_rows, batch_size=BULK_BATCH)
        batch.status = ImportBatch.STATUS_IMPORTED
        batch.imported_rows = len(line_rows)
        batch.save()

    task.status = BillTask.STATUS_IMPORTED
    task.save(update_fields=["status", "updated_at"])

    return batch


# ---------------------------------------------------------------------------
# 同步（轮询→导入）与重试死信
# ---------------------------------------------------------------------------

def sync_task(task: BillTask, merchant: Merchant) -> dict:
    """一键：轮询 → 就绪则导入。"""
    try:
        poll_task(task)
    except channel.ChannelError as e:
        raise ReconError(502, "poll_failed", str(e)) from e

    if task.status == BillTask.STATUS_READY and task.download_url:
        batch = import_task(task, task.download_url, merchant)
        return {"status": "imported", "batch_id": batch.id, "imported_rows": batch.imported_rows}
    if task.status == BillTask.STATUS_IMPORTED:
        return {"status": "imported", "batch_id": None, "idempotent": True}
    # generating / pending
    return {"status": task.status, "retry_after": 2}


# ---------------------------------------------------------------------------
# 差错查询与导出
# ---------------------------------------------------------------------------

def list_discrepancies(merchant: Merchant, bill_date=None, kind=None, status=None):
    """差错列表（按 bill_date、kind、id 升序）。"""
    qs = Discrepancy.objects.filter(merchant=merchant)
    if bill_date:
        qs = qs.filter(bill_date=bill_date)
    if kind:
        qs = qs.filter(kind=kind)
    if status:
        qs = qs.filter(status=status)
    qs = qs.order_by("bill_date", "kind", "id")
    rows = []
    with CaptureQueriesContext(connection) as ctx:
        items = list(qs)
        for d in items:
            m = Merchant.objects.get(pk=d.merchant_id)
            rows.append(
                {
                    "id": d.id,
                    "merchant_code": m.code,
                    "merchant_name": m.name,
                    "bill_date": d.bill_date.isoformat(),
                    "kind": d.kind,
                    "channel_order_no": d.channel_order_no,
                    "local_order_no": d.local_order_no,
                    "channel_amount_cents": d.channel_amount_cents,
                    "local_amount_cents": d.local_amount_cents,
                    "diff_cents": d.diff_cents,
                    "status": d.status,
                }
            )
    return rows, len(ctx.captured_queries)


CSV_HEADER = "id,merchant_code,bill_date,kind,channel_order_no,local_order_no,channel_amount_cents,local_amount_cents,diff_cents,status"


def export_discrepancies_csv(merchant: Merchant, bill_date=None, kind=None, status=None) -> str:
    """差错 CSV（q2 绿锚，六分支格式一致）：UTF-8、LF、确定性排序、无引号转义需求字段。"""
    rows, _ = list_discrepancies(merchant, bill_date, kind, status)
    lines = [CSV_HEADER]
    for r in rows:
        lines.append(
            ",".join(
                [
                    str(r["id"]),
                    r["merchant_code"],
                    r["bill_date"],
                    r["kind"],
                    r["channel_order_no"],
                    r["local_order_no"],
                    "" if r["channel_amount_cents"] is None else str(r["channel_amount_cents"]),
                    "" if r["local_amount_cents"] is None else str(r["local_amount_cents"]),
                    str(r["diff_cents"]),
                    r["status"],
                ]
            )
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 死信
# ---------------------------------------------------------------------------

def list_dead_jobs(merchant: Merchant):
    return [
        {
            "id": j.id,
            "kind": j.kind,
            "task_id": j.task.task_id if j.task else None,
            "merchant_code": merchant.code,
            "attempts": j.attempts,
            "max_attempts": j.max_attempts,
            "last_error": j.last_error,
            "status": j.status,
        }
        for j in DeadJob.objects.filter(merchant=merchant).order_by("id")
    ]


def requeue_dead_job(job_id: int, merchant: Merchant) -> DeadJob:
    """死信重排：attempts 清零、状态回 queued（供后续轮询与前端重试按钮使用）。"""
    try:
        job = DeadJob.objects.get(pk=job_id, merchant=merchant)
    except DeadJob.DoesNotExist:
        raise ReconError(404, "dead_job_not_found", f"死信不存在: {job_id}") from None
    job.attempts = 0
    job.status = DeadJob.STATUS_QUEUED
    job.last_error = ""
    job.save()
    return job
