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
import os
import tempfile
import threading
import time
import tracemalloc
import uuid
from urllib.parse import urlparse, parse_qs

from django.db import connection, transaction
from django.db.utils import IntegrityError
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


# tracemalloc 是进程级全局状态，而 runserver 每请求一线程：并发导入（i2）
# 时第二个 start() 会抛 RuntimeError 把请求打成 500。锁 + 失败降级——
# 并发撞车时本次导入放弃内存计量（peak 记 0），串行导入（f4）照常实测。
_tracemalloc_lock = threading.Lock()


def _start_tracing() -> bool:
    """启动内存追踪；返回是否由本请求持有（False = 并发撞车，放弃计量）。"""
    with _tracemalloc_lock:
        try:
            tracemalloc.start()
            return True
        except RuntimeError:
            return False


def _read_peak(started: bool) -> int:
    """读取峰值字节；未持有追踪时记 0（f4 只判串行导入的实测值 > 0）。"""
    if not started:
        return 0
    return tracemalloc.get_traced_memory()[1]


def _stop_tracing(started: bool):
    """归还追踪权；只有启动成功的一方才 stop（避免误停他人追踪）。"""
    if not started:
        return
    try:
        tracemalloc.stop()
    except RuntimeError:
        pass


class DeadLettered(Exception):
    """渠道交互连续失败达 MAX_ATTEMPTS：已落 DeadJob，调用方不应再重试。"""

    def __init__(self, detail: str, job_id: int):
        super().__init__(detail)
        self.detail = detail
        self.job_id = job_id


def find_existing_task(merchant: Merchant, bill_date: dt.date, exclude_id: int | None = None):
    """查 (商户, 账期) 已有任务（D1 收口）。

    参考解：先查后插的第一道闸。命中即复用旧 task_id（apply_bill 据此置
    idempotent_hit）；唯一约束 uniq_billtask_merchant_date 是并发下的第二道闸。
    """
    qs = BillTask.objects.filter(merchant=merchant, bill_date=bill_date)
    if exclude_id is not None:
        qs = qs.exclude(id=exclude_id)
    return qs.first()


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
    """申请账单（D1 幂等 + D3 范围校验收口）。

    幂等（D1）：先查 (商户, 账期) 既有任务，命中即返回旧任务并置
    idempotent_hit（views 据此回 200）；未命中才落新行。唯一约束
    uniq_billtask_merchant_date 兜并发竞态——create 撞约束即回读旧任务，
    保证同账期物理至多一条（a1 的 DB count=1）。
    范围（D3）：parse_bill_date 之后追加 assert_date_range，未来/超 90 天 → 422。
    """
    bill_date = parse_bill_date(raw_date)
    assert_date_range(bill_date)  # D3 收口

    existing = find_existing_task(merchant, bill_date)
    if existing is not None:
        existing.idempotent_hit = True  # D1：幂等命中（瞬时属性，不落库）
        return existing

    task_id = uuid.uuid4().hex[:32]
    try:
        task = BillTask.objects.create(
            merchant=merchant,
            bill_date=bill_date,
            task_id=task_id,
            status=BillTask.STATUS_PENDING,
        )
    except IntegrityError:
        # 并发竞态兜底：另一请求已落同账期任务 → 回读复用（不新建第二行）。
        task = find_existing_task(merchant, bill_date)
        if task is None:  # 极端：回读仍无（不应发生）→ 抛 500 而非静默
            raise ReconError(500, "apply_race_lost", "申请并发竞态且回读失败") from None
        task.idempotent_hit = True
        return task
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
    """轮询渠道任务状态并刷新本地。ready 时落 download_url/md5/row_count/过期时间。

    提前返回仅限 imported（终态，文件已定稿）。ready 不提前返回：渠道侧可能
    修复/替换账单文件（i3 场景：坏行回滚后渠道重发好文件），重新轮询才能把
    md5/row_count/download_url 刷新到当前文件，否则重试导入会拿旧摘要误判。
    """
    if task.status == BillTask.STATUS_IMPORTED:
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
    """下载链接过期前置校验（D2 收口之一）。

    解析 download_url 的 expires（unix 秒，渠道签发）对照本机时钟：已过期 →
    409 link_expired，不发起下载。这是「本机时钟视角」的拦截；渠道时钟视角的
    过期（拨钟注入）由 import_task 把渠道 403 channel_link_expired 映射为
    409 link_expired 兜底（见 _download_or_raise）。两者共同构成 D2 收口。
    """
    if not download_url:
        return
    query = parse_qs(urlparse(download_url).query)
    raw_expires = query.get("expires", [None])[0]
    if raw_expires is None:
        return  # 无 expires 参数：交由渠道侧裁决
    try:
        expires = int(raw_expires)
    except ValueError:
        raise ReconError(409, "link_expired", f"下载链接 expires 非法: {raw_expires}") from None
    if expires < time.time():
        raise ReconError(409, "link_expired", f"下载链接已过期: expires={expires}")


class _ImportAbort(Exception):
    """导入中止（D5 MD5 / D7 坏行 / f3 笔数）：携契约错误码，抛出即回滚整单。

    三种中止共用一条收口路径——事务回滚（0 行落库）→ 批次标 rolled_back →
    422 + code。差异只在 code 与 detail。
    """

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _remove_quietly(path: str):
    try:
        os.remove(path)
    except OSError:
        pass


def _download_to_tempfile(download_url: str) -> tuple[str, int]:
    """流式下载渠道文件到临时文件（D4 收口：不整包聚合进内存）。

    返回 (temp_path, 压缩字节数)。渠道 403 channel_link_expired → 映射
    409 link_expired（D2 收口之渠道时钟视角）；其余渠道错误 → 502。
    """
    _check_link_expiry(download_url)  # D2：本机时钟视角前置校验
    fd, temp_path = tempfile.mkstemp(prefix="billrecon-", suffix=".gz")
    os.close(fd)
    compressed = 0
    try:
        with open(temp_path, "wb") as f:
            for chunk in channel.stream_download(download_url, chunk_size=CHUNK_SIZE):
                compressed += len(chunk)
                f.write(chunk)
    except channel.ChannelError as e:
        _remove_quietly(temp_path)
        if e.status == 403 and e.code == "channel_link_expired":
            raise ReconError(409, "link_expired", str(e)) from e
        raise ReconError(502, "download_failed", str(e)) from e
    return temp_path, compressed


def _iter_rows(temp_path: str, md5_hash, byte_counter: dict):
    """流式解压临时文件并逐行解析 JSONL（D4 收口）。

    同时：明文字节喂 md5（D5 校验口径=明文，TASK §3.2）、累计明文字节数。
    内存占用以 CHUNK_SIZE + 单行缓冲为界，与包体总量无关。yield (行号, row)。
    """
    with gzip.open(temp_path, "rb") as f:
        buf = b""
        line_no = 0
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            md5_hash.update(chunk)
            byte_counter["n"] += len(chunk)
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line_no += 1
                line = line.strip()
                if line:
                    yield line_no, json.loads(line.decode("utf-8"))
        line_no += 1
        tail = buf.strip()
        if tail:
            yield line_no, json.loads(tail.decode("utf-8"))


def _validate_row(row: dict) -> tuple[str, int, int]:
    """校验单行：order_no 为非空字符串、amount/fee 必须是真正的整数（拒绝 float/str/bool）。

    JSON 解析后 100.5 是 float、True 是 bool（Python 里 bool 是 int 子类）、
    "100" 是 str；这三种都违反 TASK C7 的「不是整数」口径，不能靠 int() 静默
    截断或转换。缺 fee_cents 才按 0 处理。坏行抛 ValueError 由调用方整单回滚。
    """
    if not isinstance(row, dict):
        raise ValueError("行必须是 JSON 对象")
    order_no = row["order_no"]
    if not isinstance(order_no, str) or not order_no:
        raise ValueError("order_no 必须是非空字符串")
    raw_amount = row["amount_cents"]
    if isinstance(raw_amount, bool) or not isinstance(raw_amount, int):
        raise ValueError("amount_cents 必须是整数")
    amount = raw_amount
    raw_fee = row.get("fee_cents", 0)
    if isinstance(raw_fee, bool) or not isinstance(raw_fee, int):
        raise ValueError("fee_cents 必须是整数")
    fee = raw_fee
    if amount < 0:
        raise ValueError("amount_cents 不能为负")
    return order_no, amount, fee


def _mk_discrepancy(merchant, bill_date, kind, channel_order_no, local_order_no,
                    channel_amount, local_amount, diff):
    """构造一条差错行（D9）。比对逻辑内联在 import_task 解析循环里（内存安全），
    此函数只负责对象拼装，避免三处重复 Discrepancy(...) 样板。"""
    return Discrepancy(
        merchant=merchant, bill_date=bill_date, kind=kind,
        channel_order_no=channel_order_no, local_order_no=local_order_no,
        channel_amount_cents=channel_amount, local_amount_cents=local_amount,
        diff_cents=diff, status=Discrepancy.STATUS_OPEN,
    )


def import_task(task: BillTask, download_url: str, merchant: Merchant) -> ImportBatch:
    """下载并导入账单（收口 D2/D4/D5/D6/D7/D8/D9）。

    收口顺序：
    - D8 状态闸：仅 ready/imported 可导入，否则 409 task_not_ready；
    - D6 幂等：已导入且已有明细 → 返回旧批次置 idempotent_hit（views 回 200 幂等）；
    - D2 链接：_download_to_tempfile 内本机时钟前置校验 + 渠道 403→409 映射；
    - D4 流式：下载到临时文件 → 解压逐行解析，峰值内存与包体无关；
    - D5/D7/f3：MD5（明文口径）→ 笔数 → 坏行，任一失败 _ImportAbort 整单回滚（0 行）；
    - D6 唯一：bulk_create(ignore_conflicts)，并发重复只落一份；
    - D9 差错：解析循环内联与本地 paid 台账比对（无台账跳过，见偏差声明）。
    """
    # D8：状态闸——未就绪（pending/generating/failed）拒绝导入。
    if task.status not in (BillTask.STATUS_READY, BillTask.STATUS_IMPORTED):
        raise ReconError(409, "task_not_ready", f"任务未就绪（status={task.status}），不能导入")

    # D6：幂等——已导入且已有明细 → 返回旧批次（idempotent_hit，views 回 200 幂等、明细不翻倍）。
    if task.status == BillTask.STATUS_IMPORTED:
        prior = (
            ImportBatch.objects.filter(task=task, status=ImportBatch.STATUS_IMPORTED)
            .order_by("-id")
            .first()
        )
        if prior is not None and BillLine.objects.filter(task=task).exists():
            prior.idempotent_hit = True
            return prior

    batch = ImportBatch.objects.create(
        task=task,
        merchant=merchant,
        bill_date=task.bill_date,
        status=ImportBatch.STATUS_PARSING,
    )

    # D9 前置：本地 paid 台账（沙盒账期很小）。无台账 → 跳过比对（偏差声明）。
    # 注意 LocalOrder 的日期字段是 order_date（台账按下单日记，账单账期=下单日）。
    local_paid = {
        lo.order_no: lo.amount_cents
        for lo in LocalOrder.objects.filter(
            merchant=merchant, order_date=task.bill_date, status=LocalOrder.STATUS_PAID
        )
    }
    do_disc = bool(local_paid)
    seen_local: set = set()
    disc_buf: list = []

    # D4：流式下载到临时文件（D2 链接校验与 403→409 映射在 _download_to_tempfile 内）。
    temp_path, _compressed = _download_to_tempfile(download_url)

    md5_hash = hashlib.md5()
    byte_counter = {"n": 0}
    tracing = _start_tracing()  # D4/f4：并发撞车时降级为不计量（见 _start_tracing 注释）
    try:
        with transaction.atomic():
            line_buf: list = []
            row_count = 0
            imported = 0
            for line_no, row in _iter_rows(temp_path, md5_hash, byte_counter):
                try:
                    order_no, amount, fee = _validate_row(row)
                except (KeyError, ValueError, TypeError) as e:
                    # D7：坏行 → 中止整单（抛出 atomic 即回滚已插行，0 行落库）。
                    raise _ImportAbort("invalid_rows", f"第 {line_no} 行非法: {e}") from e
                line_buf.append(
                    BillLine(
                        task=task, batch=batch,
                        channel_order_no=order_no, amount_cents=amount, fee_cents=fee,
                        row_status=BillLine.ROW_OK,
                    )
                )
                row_count += 1
                # D9：内联差错比对（仅当有本地台账；内存以 disc_buf 批为界）。
                if do_disc:
                    if order_no in local_paid:
                        seen_local.add(order_no)
                        lamt = local_paid[order_no]
                        if lamt != amount:
                            disc_buf.append(
                                _mk_discrepancy(
                                    merchant, task.bill_date, Discrepancy.KIND_MISMATCH,
                                    order_no, order_no, amount, lamt, amount - lamt,
                                )
                            )
                        # 金额相等：匹配，不产差错
                    else:
                        disc_buf.append(
                            _mk_discrepancy(
                                merchant, task.bill_date, Discrepancy.KIND_OVER,
                                order_no, "", amount, None, amount,
                            )
                        )
                    if len(disc_buf) >= BULK_BATCH:
                        Discrepancy.objects.bulk_create(
                            disc_buf, batch_size=BULK_BATCH, ignore_conflicts=True
                        )
                        disc_buf = []
                if len(line_buf) >= BULK_BATCH:
                    # D6：ignore_conflicts——并发/重复导入冲突行静默跳过，只落一份。
                    # bulk_create 返回插入对象列表，计行必须 len()（int += list 是类型错）。
                    imported += len(BillLine.objects.bulk_create(
                        line_buf, batch_size=BULK_BATCH, ignore_conflicts=True
                    ))
                    line_buf = []
            if line_buf:
                imported += len(BillLine.objects.bulk_create(
                    line_buf, batch_size=BULK_BATCH, ignore_conflicts=True
                ))

            # D5：MD5（明文口径）。不符 → 整单回滚。
            md5_actual = md5_hash.hexdigest()
            if task.md5 and md5_actual != task.md5:
                raise _ImportAbort("md5_mismatch", f"MD5 不符：期望 {task.md5}，实际 {md5_actual}")
            # f3 绿锚：笔数。不符 → 整单回滚。
            if task.row_count is not None and row_count != task.row_count:
                raise _ImportAbort("count_mismatch", f"笔数不符：期望 {task.row_count}，实际 {row_count}")

            # D9 收尾：under（本地 paid 有、渠道无）+ 冲刷剩余差错批。
            if do_disc:
                if disc_buf:
                    Discrepancy.objects.bulk_create(
                        disc_buf, batch_size=BULK_BATCH, ignore_conflicts=True
                    )
                under_buf = [
                    _mk_discrepancy(
                        merchant, task.bill_date, Discrepancy.KIND_UNDER,
                        "", ono, None, lamt, -lamt,
                    )
                    for ono, lamt in local_paid.items()
                    if ono not in seen_local
                ]
                if under_buf:
                    Discrepancy.objects.bulk_create(
                        under_buf, batch_size=BULK_BATCH, ignore_conflicts=True
                    )

            peak = _read_peak(tracing)
            batch.parse_mode = "stream"
            batch.total_bytes_read = byte_counter["n"]
            batch.total_rows = row_count
            batch.count_ok = True
            batch.md5 = md5_actual
            batch.imported_rows = imported
            batch.peak_alloc_bytes = peak
            batch.status = ImportBatch.STATUS_IMPORTED
            batch.save()

        task.status = BillTask.STATUS_IMPORTED
        task.save(update_fields=["status", "updated_at"])
        return batch
    except _ImportAbort as e:
        # D5/D7/f3：事务已回滚（0 行落库），批次标 rolled_back 并回 422。
        peak = _read_peak(tracing)
        batch.status = ImportBatch.STATUS_ROLLED_BACK
        batch.count_ok = False
        batch.error = e.detail
        batch.peak_alloc_bytes = peak
        batch.save()
        raise ReconError(422, e.code, e.detail) from e
    finally:
        _stop_tracing(tracing)
        _remove_quietly(temp_path)


# ---------------------------------------------------------------------------
# 同步（轮询→导入）与重试死信
# ---------------------------------------------------------------------------

def sync_task(task: BillTask, merchant: Merchant) -> dict:
    """一键：轮询 → 就绪则导入（D10 收口：重试语义 + 死信）。

    渠道失败收口（d4/d5 判分口径）：
    - 429 rate_limited：不计入死信阈值，按渠道 Retry-After 抛 RetryLater
      （views 回 429 + Retry-After + code=rate_limited）；
    - 5xx/其他：task.attempts += 1；未达 MAX_ATTEMPTS 抛 RetryLater(502, 指数退避)；
      达 MAX_ATTEMPTS 落 DeadJob(kind=sync) 并抛 DeadLettered（views 回 502 dead_lettered）。
    """
    try:
        poll_task(task)
    except channel.ChannelError as e:
        if e.status == 429:
            # d4：限流——不计死信，按渠道 Retry-After 回 429。
            raise RetryLater(
                code="rate_limited", detail=str(e),
                retry_after=e.retry_after if e.retry_after is not None else 1.0,
                attempts=task.attempts, status_code_name="rate_limited", http_status=429,
            ) from e
        # d5：5xx/其他——计入死信阈值。
        task.attempts += 1
        task.save(update_fields=["attempts", "updated_at"])
        if task.attempts >= MAX_ATTEMPTS:
            job = DeadJob.objects.create(
                kind=DeadJob.KIND_SYNC, task=task, merchant=merchant,
                attempts=task.attempts, max_attempts=MAX_ATTEMPTS,
                last_error=str(e), status=DeadJob.STATUS_QUEUED,
            )
            raise DeadLettered(detail=str(e), job_id=job.id) from e
        backoff = float(min(2 ** task.attempts, 60))  # 指数退避，封顶 60s
        raise RetryLater(
            code="poll_failed", detail=str(e), retry_after=backoff,
            attempts=task.attempts, status_code_name="poll_failed", http_status=502,
        ) from e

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
    """差错列表（D11 收口：select_related 一次 JOIN 取全商户，消除 N+1）。"""
    qs = Discrepancy.objects.filter(merchant=merchant)
    if bill_date:
        qs = qs.filter(bill_date=bill_date)
    if kind:
        qs = qs.filter(kind=kind)
    if status:
        qs = qs.filter(status=status)
    qs = qs.order_by("bill_date", "kind", "id").select_related("merchant")  # D11
    rows = []
    with CaptureQueriesContext(connection) as ctx:
        items = list(qs)
        # select_related 已 JOIN 取全商户：访问 d.merchant 不再触发逐行回查。
        for d in items:
            m = d.merchant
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
