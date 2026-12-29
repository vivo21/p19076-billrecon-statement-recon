"""billrecon 数据模型（TASK §3 契约）。

金额一律以「分」为单位的 BigInt（amount_cents/fee_cents/diff_cents），
禁止 float；账单日期为 date，时间戳为 timestamptz（USE_TZ=True，存 UTC）。

基线（main）与参考解的模型差异只在两处约束：
- BillTask 的 (merchant, bill_date) 唯一约束（申请幂等的物理收口）；
- BillLine 的 (task, channel_order_no) 唯一约束（导入幂等/明细唯一的物理收口）。
其余字段六分支一致——判分器直查这些表列（TASK §3.6 契约）。
"""
from django.db import models


class Merchant(models.Model):
    """商户（合成）：code 为判分定位键（m01/m02/m03/v-m01..v-m03）。"""

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)
    channel_merchant_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "reconapp_merchant"
        ordering = ["code"]


class BillTask(models.Model):
    """账单申请任务：商户 × 账期 至多一条（solution/alt 有唯一约束；基线无）。

    status 状态机：pending → generating → ready → imported；failed 为终态可重试。
    attempts 记录渠道交互（轮询/下载）累计失败次数，达到上限入 DeadJob。
    """

    STATUS_PENDING = "pending"
    STATUS_GENERATING = "generating"
    STATUS_READY = "ready"
    STATUS_IMPORTED = "imported"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "pending"),
        (STATUS_GENERATING, "generating"),
        (STATUS_READY, "ready"),
        (STATUS_IMPORTED, "imported"),
        (STATUS_FAILED, "failed"),
    ]

    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="tasks")
    bill_date = models.DateField()
    task_id = models.CharField(max_length=32, unique=True)  # 渠道任务号（uuid hex 前 32）
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    channel_task_id = models.CharField(max_length=64, blank=True, default="")
    download_url = models.TextField(blank=True, default="")
    url_expires_at = models.DateTimeField(null=True, blank=True)
    md5 = models.CharField(max_length=32, blank=True, default="")
    row_count = models.IntegerField(null=True, blank=True)
    attempts = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "reconapp_billtask"
        ordering = ["id"]
        constraints = [
            # 申请幂等的物理收口：(商户, 账期) 至多一条任务。基线缺失（a1 红），
            # solution/alt 由此 migration 添加；apply_bill 先查后插 + 冲突捕获双保险。
            models.UniqueConstraint(
                fields=["merchant", "bill_date"],
                name="uniq_billtask_merchant_date",
            )
        ]


class ImportBatch(models.Model):
    """导入批次：一次 import/sync 调用一行；失败/回滚也留痕。"""

    STATUS_PARSING = "parsing"
    STATUS_IMPORTED = "imported"
    STATUS_FAILED = "failed"
    STATUS_ROLLED_BACK = "rolled_back"
    STATUS_CHOICES = [
        (STATUS_PARSING, "parsing"),
        (STATUS_IMPORTED, "imported"),
        (STATUS_FAILED, "failed"),
        (STATUS_ROLLED_BACK, "rolled_back"),
    ]

    task = models.ForeignKey(BillTask, on_delete=models.CASCADE, related_name="batches")
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="batches")
    bill_date = models.DateField()
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PARSING)
    total_rows = models.IntegerField(default=0)
    imported_rows = models.IntegerField(default=0)
    md5 = models.CharField(max_length=32, blank=True, default="")
    count_ok = models.BooleanField(default=False)
    error = models.TextField(blank=True, default="")
    # 解析期内存画像（f4 判分直查；stream 模式峰值应远小于包体）
    parse_mode = models.CharField(max_length=16, blank=True, default="")
    peak_alloc_bytes = models.BigIntegerField(default=0)
    total_bytes_read = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "reconapp_importbatch"
        ordering = ["id"]


class BillLine(models.Model):
    """账单明细：渠道账单逐行落库；金额单位为分。"""

    ROW_OK = "ok"
    ROW_BAD = "bad"
    ROW_CHOICES = [(ROW_OK, "ok"), (ROW_BAD, "bad")]

    task = models.ForeignKey(BillTask, on_delete=models.CASCADE, related_name="lines")
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="lines")
    channel_order_no = models.CharField(max_length=64)
    amount_cents = models.BigIntegerField()
    fee_cents = models.BigIntegerField(default=0)
    row_status = models.CharField(max_length=8, choices=ROW_CHOICES, default=ROW_OK)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "reconapp_billline"
        ordering = ["id"]
        constraints = [
            # 明细唯一/导入幂等的物理收口：同任务内渠道订单号唯一。基线缺失
            # （重复导入翻倍，i1/i2 红，evade-2 规避面），solution/alt 由此
            # migration 添加；import 用 bulk_create(ignore_conflicts) + 冲突
            # 后读旧值实现幂等，并发重复导入也只落一份。
            models.UniqueConstraint(
                fields=["task", "channel_order_no"],
                name="uniq_billline_task_order",
            )
        ]


class LocalOrder(models.Model):
    """本地订单台账（对账左岸）：status=paid 参与差错比对，refunded 不参与。"""

    STATUS_PAID = "paid"
    STATUS_REFUNDED = "refunded"
    STATUS_CHOICES = [(STATUS_PAID, "paid"), (STATUS_REFUNDED, "refunded")]

    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="orders")
    order_date = models.DateField()
    order_no = models.CharField(max_length=64)
    amount_cents = models.BigIntegerField()
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PAID)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "reconapp_localorder"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["merchant", "order_date", "order_no"],
                name="uniq_localorder_merchant_date_no",
            )
        ]


class Discrepancy(models.Model):
    """差错行：导入事务内与本地台账比对产出（TASK §3.4 判定规则）。

    kind 口径（行业惯例，TASK §3.4 与偏差声明）：
    - over（长款）：渠道账单有明细、本地 paid 台账无对应订单；
    - under（短款）：本地 paid 台账有订单、渠道账单无对应明细；
    - amount_mismatch：两侧都有但金额（分）不等，diff_cents = 渠道 − 本地（带符号）。
    """

    KIND_OVER = "over"
    KIND_UNDER = "under"
    KIND_MISMATCH = "amount_mismatch"
    KIND_CHOICES = [(KIND_OVER, "over"), (KIND_UNDER, "under"), (KIND_MISMATCH, "amount_mismatch")]

    STATUS_OPEN = "open"
    STATUS_RESOLVED = "resolved"
    STATUS_CHOICES = [(STATUS_OPEN, "open"), (STATUS_RESOLVED, "resolved")]

    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="discrepancies")
    bill_date = models.DateField()
    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    channel_order_no = models.CharField(max_length=64, blank=True, default="")
    local_order_no = models.CharField(max_length=64, blank=True, default="")
    channel_amount_cents = models.BigIntegerField(null=True, blank=True)
    local_amount_cents = models.BigIntegerField(null=True, blank=True)
    diff_cents = models.BigIntegerField(default=0)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_OPEN)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "reconapp_discrepancy"
        ordering = ["id"]
        constraints = [
            # 同一商户、账期、差错类型、两侧订单号的差错行只能有一条：
            # 并发重复导入时 bulk_create(ignore_conflicts=True) 的物理收口。
            models.UniqueConstraint(
                fields=[
                    "merchant",
                    "bill_date",
                    "kind",
                    "channel_order_no",
                    "local_order_no",
                ],
                name="uniq_discrepancy_bill_order",
            )
        ]


class DeadJob(models.Model):
    """死信：渠道交互（轮询/下载/导入）连续失败达 max_attempts 后落入。"""

    KIND_SYNC = "sync"
    KIND_IMPORT = "import"
    KIND_CHOICES = [(KIND_SYNC, "sync"), (KIND_IMPORT, "import")]

    STATUS_QUEUED = "queued"
    STATUS_DEAD = "dead"
    STATUS_CHOICES = [(STATUS_QUEUED, "queued"), (STATUS_DEAD, "dead")]

    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    task = models.ForeignKey(
        BillTask, on_delete=models.CASCADE, related_name="dead_jobs", null=True, blank=True
    )
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="dead_jobs")
    attempts = models.IntegerField(default=0)
    max_attempts = models.IntegerField(default=5)
    last_error = models.TextField(blank=True, default="")
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_QUEUED)
    next_run_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "reconapp_deadjob"
        ordering = ["id"]
