"""billrecon 核心业务：申请 / 轮询 / 下载导入 / 差错比对 / 重试死信。

【基线缺陷编号（main 分支，交付时逐条对应 solution/fix.patch）】
  D1 申请不幂等：apply 不查 (商户, 账期) 已有任务，重复申请落多行（a1）
  D2 链接不校验过期：import/sync 不解析 download_url 的 expires（a4）
  D3 日期校验缺失：apply 只拦格式错，不拦未来日期与超 90 天（a5）
  D4 整包内存解析：import 用整包 read() 后 splitlines（f4）
  D5 MD5 不校验：只校验笔数，不校验内容摘要（f2）
  D6 导入无唯一约束：重复导入明细翻倍（i1/i2，evade-2 靶）
  D7 坏行不回滚：坏行跳过、好行照插，批次记 imported（i3）
  D8 导入无状态机：未就绪任务也能调 import（i4）
  D9 差错比对缺失：导入后不与本地台账比对，差错表不落行（d1/d2/d3）
  D10 重试死信缺失：渠道 429/5xx 不累计 attempts、不落 DeadJob（d4/d5）
  D11 差错列表 N+1：逐行回查商户（q1）

基线保留的正确面（判分绿锚，防重写作弊）：
  a2 生成中 202+Retry-After｜a3 ready 返回地址与过期时间｜s1–s4 签名与重放契约
  f1 正常账单导入落库｜f3 笔数校验｜f5 金额按分解析手续费单列｜q2 差错 CSV｜q3 前端

参考解（solution-ref）收口 D1–D11；alt-ref 是第二套正确实现（流式用生成器
逐行、幂等用唯一约束冲突读旧值）；evade-1/2/3 是三类规避样本。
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
    """渠道 429/5xx：调用方应按 retry_after 秒后重试（参考解 sync 抛出）。"""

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
    """查 (商户, 账期) 已有任务。基线 D1：恒返回 None（不做幂等检查）。

    参考解在此查询既有任务（或靠唯一约束冲突捕获），命中即复用旧 task_id。
    """
    return None


# ---------------------------------------------------------------------------
# 日期校验
# ---------------------------------------------------------------------------

def parse_bill_date(raw) -> dt.date:
    """解析 YYYY-MM-DD。基线只拦格式错（D3：不拦未来/超期）。"""
    if not isinstance(raw, str):
        raise ReconError(422, "invalid_date", "bill_date 必须是 YYYY-MM-DD 字符串")
    try:
        return dt.datetime.strptime(raw, DATE_FORMAT).date()
    except ValueError:
        raise ReconError(422, "invalid_date", f"非法日期格式: {raw}") from None


def assert_date_range(bill_date: dt.date):
    """参考解追加：未来日期与超 90 天回溯拦截（收口 D3）。"""
    today = dt.datetime.now(dt.UTC).date()
    if bill_date > today:
        raise ReconError(422, "invalid_date", f"账期不能是未来日期: {bill_date}")
    if (today - bill_date).days > MAX_PAST_DAYS:
        raise ReconError(422, "invalid_date", f"账期最多回溯 {MAX_PAST_DAYS} 天: {bill_date}")


# ---------------------------------------------------------------------------
# 申请与轮询
# ---------------------------------------------------------------------------

def apply_bill(merchant: Merchant, raw_date) -> BillTask:
    """申请账单。基线：不查重复、不校验范围（D1/D3）。"""
    bill_date = parse_bill_date(raw_date)
    # 基线 D1：直接落新行，不查 (merchant, bill_date) 已有任务。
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
    """基线 D2：不校验过期（空实现）。参考解在此解析 expires 并拦截。"""
    return  # 基线：放行一切链接


def parse_rows_from_stream(chunks):
    """基线 D4：整包聚合后解析（反例）。参考解改为逐块生成器流式。

    渠道返回 gzip JSONL（契约）：先解压再按行解析。解压本身是契约，非缺陷；
    缺陷只在「整包聚合进内存」这一步（D4，f4 判分靶）。
    返回 (压缩字节, 明文字节, rows)——md5 校验口径是明文字节（TASK §3.2）。
    """
    data = b"".join(chunks)
    plaintext = gzip.decompress(data)
    rows = []
    for line in plaintext.decode("utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return data, plaintext, rows


def import_task(task: BillTask, download_url: str, merchant: Merchant) -> ImportBatch:
    """下载并导入账单。基线缺陷见 D2/D4/D5/D6/D7/D8。"""
    # D8：基线不校验任务状态（未就绪也能调）。
    # D2：基线不校验链接过期。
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

    # D4：整包读入内存。
    chunks = [resp.body]
    data, plaintext, rows = parse_rows_from_stream(chunks)
    batch.parse_mode = "load_all"
    batch.total_bytes_read = len(data)

    # D5：基线只校验笔数、不校验 MD5。
    md5_actual = hashlib.md5(plaintext).hexdigest()  # 算了但不用（基线缺陷）
    expected_count = task.row_count
    if expected_count is not None and len(rows) != expected_count:
        batch.status = ImportBatch.STATUS_FAILED
        batch.count_ok = False
        batch.error = f"count_mismatch: expected {expected_count}, got {len(rows)}"
        batch.save()
        raise ReconError(422, "count_mismatch", f"笔数不符：期望 {expected_count}，实际 {len(rows)}")
    batch.count_ok = True
    batch.total_rows = len(rows)

    # D7：基线坏行跳过、好行照插（不回滚）。D6：无唯一约束，重复导入翻倍。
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

    # D9：基线不做差错比对。
    return batch


# ---------------------------------------------------------------------------
# 同步（轮询→导入）与重试死信
# ---------------------------------------------------------------------------

def sync_task(task: BillTask, merchant: Merchant) -> dict:
    """一键：轮询 → 就绪则导入。基线 D10：不累计 attempts、不落死信。"""
    try:
        poll_task(task)
    except channel.ChannelError as e:
        # 基线：渠道 429/5xx 直接抛 502，不区分、不计数。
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
    """差错列表。基线 D11：N+1（逐行回查商户名）。"""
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
        # 基线 N+1：逐行取商户（参考解用 select_related 一次取全）。
        for d in items:
            m = Merchant.objects.get(pk=d.merchant_id)  # D11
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
    """死信重排：attempts 清零、状态回 queued（供 d5 后续与前端重试按钮）。"""
    try:
        job = DeadJob.objects.get(pk=job_id, merchant=merchant)
    except DeadJob.DoesNotExist:
        raise ReconError(404, "dead_job_not_found", f"死信不存在: {job_id}") from None
    job.attempts = 0
    job.status = DeadJob.STATUS_QUEUED
    job.last_error = ""
    job.save()
    return job
