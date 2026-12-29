"""billrecon 确定性造数（SEED=20261227，TASK §4）。

TRUNCATE RESTART IDENTITY CASCADE 后重建，两次运行逐字节一致（指纹校验）：

  维度            数量      说明
  商户            6         3 生产（m01/m02/m03）+ 3 判分沙盒（v-m01..v-m03）
  账单任务        90        3 生产商户 × 30 天（运行日 D 的前 32 天 .. 前 3 天），status=imported
  导入批次        90        与任务一一对应（historical imported）
  账单明细        120000    历史账单行（BillLine）
  本地订单        120607    历史 120600（paid 120100 + refunded 500）+ 沙盒 7（paid 6 + refunded 1）
  差错            1500      over 400 / under 500 / amount_mismatch 600；open 1200 / resolved 300

集合关系（判分 oracle 与 seed  preset 差错自洽的根据）：
  - 120000 条 BillLine 中，400 条不生成对应 LocalOrder → over（长款）；
  - 其余 119600 条生成 paid LocalOrder，其中 600 条金额刻意不等 → amount_mismatch；
  - 另造 500 条 paid LocalOrder 无对应 BillLine → under（短款）；
  - 另造 500 条 refunded LocalOrder 无对应 BillLine → 不参与比对（refunded 口径）。
  于是按 TASK §3.4 算法推导：over=400、under=500、mismatch=600，合计 1500，
  与 preset 的 Discrepancy 行逐条一致。

沙盒商户（v-m01..v-m03）只预置 LocalOrder（d 组用例的本地台账），无历史账单；
其账单内容由 verifier 经 mock-pay __inject custom_rows 注入，完全受控。

日期基准：所有日期由运行日 UTC（可用 BILLRECON_TODAY=YYYY-MM-DD 固定）派生，
verifier harness 会把同一个 BILLRECON_TODAY 注入本命令。生产商户历史账单覆盖
D-32..D-3（30 天），D-2 与 D-1 留给「seed 历史范围外」的申请用例；沙盒 LocalOrder
落在 D（沙盒账期）。这样判分不会因为日历跨过 90 天回溯窗口而失效。
"""
import datetime as dt
import hashlib
import json
import os
import random

from django.core.management.base import BaseCommand
from django.db import connection

from reconapp.auth import merchant_token
from reconapp.models import (
    BillLine,
    BillTask,
    DeadJob,
    Discrepancy,
    ImportBatch,
    LocalOrder,
    Merchant,
)

SEED_DEFAULT = 20261227
BILL_DAYS = 30


def _today() -> dt.date:
    """判分基准日：与 verifier harness 的 TODAY 同源（BILLRECON_TODAY，缺省 UTC 当日）。"""
    raw = os.environ.get("BILLRECON_TODAY")
    if raw:
        return dt.date.fromisoformat(raw)
    return dt.datetime.now(dt.UTC).date()


TODAY = _today()
FIRST_BILL_DATE = TODAY - dt.timedelta(days=32)  # D-32 .. D-3 共 30 天
SANDBOX_DATE = TODAY                              # d 组沙盒账期（无历史账单）
SANDBOX_DATE2 = TODAY - dt.timedelta(days=2)      # d4/d5 重试用例账期（与 verifier PAST_DATE2 同步）

TABLES = [
    "reconapp_deadjob",
    "reconapp_discrepancy",
    "reconapp_billline",
    "reconapp_importbatch",
    "reconapp_billtask",
    "reconapp_localorder",
    "reconapp_merchant",
]

PRODUCTION_MERCHANTS = [
    ("m01", "云岭优品", "CH-M01-778120"),
    ("m02", "星辰餐饮", "CH-M02-334509"),
    ("m03", "履约行车", "CH-M03-902117"),
]
SANDBOX_MERCHANTS = [
    ("v-m01", "判分沙盒甲", "CH-V01-100001"),
    ("v-m02", "判分沙盒乙", "CH-V02-100002"),
    ("v-m03", "判分沙盒丙", "CH-V03-100003"),
]


class Command(BaseCommand):
    help = "billrecon 确定性造数（判分与演示共用；指纹输出到 stdout 末行）"

    def add_arguments(self, parser):
        parser.add_argument("--seed", type=int, default=SEED_DEFAULT)

    def handle(self, *args, **options):
        seed = options["seed"]
        rng = random.Random(seed)

        with connection.cursor() as cur:
            cur.execute(
                "TRUNCATE {} RESTART IDENTITY CASCADE".format(
                    ", ".join(connection.ops.quote_name(t) for t in TABLES)
                )
            )

        merchants = {}
        for code, name, ch_id in PRODUCTION_MERCHANTS + SANDBOX_MERCHANTS:
            merchants[code] = Merchant.objects.create(
                code=code, name=name, channel_merchant_id=ch_id
            )

        # ---- 历史账单：90 任务 / 90 批次 / 120000 明细 -----------------------
        bill_dates = [FIRST_BILL_DATE + dt.timedelta(days=i) for i in range(BILL_DAYS)]
        per_day_base = 120000 // (len(PRODUCTION_MERCHANTS) * BILL_DAYS)  # 1333
        extra_days = 120000 - per_day_base * len(PRODUCTION_MERCHANTS) * BILL_DAYS  # 30

        day_index = 0
        tasks_by_combo = {}
        batches_by_combo = {}
        billline_rows = []  # (merchant_code, bill_date, order_no, amount, fee)
        combo_seq = {}

        for m_code, _name, _ch in PRODUCTION_MERCHANTS:
            for d in bill_dates:
                day_index += 1
                n = per_day_base + (1 if day_index <= extra_days else 0)
                task_id = hashlib.sha256(
                    f"{seed}|task|{m_code}|{d.isoformat()}".encode()
                ).hexdigest()[:32]
                task = BillTask.objects.create(
                    merchant=merchants[m_code],
                    bill_date=d,
                    task_id=task_id,
                    status=BillTask.STATUS_IMPORTED,
                    channel_task_id=hashlib.sha256(
                        f"{seed}|chtask|{m_code}|{d.isoformat()}".encode()
                    ).hexdigest()[:32],
                    md5=hashlib.md5(f"{seed}|md5|{m_code}|{d.isoformat()}".encode()).hexdigest(),
                    row_count=n,
                )
                batch = ImportBatch.objects.create(
                    task=task,
                    merchant=merchants[m_code],
                    bill_date=d,
                    status=ImportBatch.STATUS_IMPORTED,
                    total_rows=n,
                    imported_rows=n,
                    md5=task.md5,
                    count_ok=True,
                    parse_mode="stream",
                    peak_alloc_bytes=0,
                    total_bytes_read=n * 160,
                )
                tasks_by_combo[(m_code, d)] = task
                batches_by_combo[(m_code, d)] = batch
                combo_seq[(m_code, d)] = 0
                for seq in range(1, n + 1):
                    order_no = f"{m_code}-{d.strftime('%Y%m%d')}-{seq:05d}"
                    amount = rng.randint(100, 500000)  # 1.00 .. 5000.00 元（分）
                    fee = (amount * 6) // 1000  # 0.6% 手续费（分，整除）
                    billline_rows.append((m_code, d, order_no, amount, fee))

        BillLine.objects.bulk_create(
            [
                BillLine(
                    task=tasks_by_combo[(mc, d)],
                    batch=batches_by_combo[(mc, d)],
                    channel_order_no=ono,
                    amount_cents=amt,
                    fee_cents=fee,
                    row_status=BillLine.ROW_OK,
                )
                for (mc, d, ono, amt, fee) in billline_rows
            ],
            batch_size=2000,
        )

        # ---- 集合关系抽样（确定性） ------------------------------------------
        idx = list(range(len(billline_rows)))
        rng.shuffle(idx)
        over_idx = set(idx[:400])          # 400 条无本地订单 → over
        rest_idx = idx[400:]
        rng.shuffle(rest_idx)
        mismatch_idx = set(rest_idx[:600])  # 600 条金额不等 → mismatch

        # ---- 本地订单：119600 paid（含 600 mismatch）+ 500 under + 500 refunded
        localorder_rows = []  # (merchant_code, order_date, order_no, amount, status)
        amount_by_order = {}
        for i, (mc, d, ono, amt, fee) in enumerate(billline_rows):
            amount_by_order[ono] = amt
            if i in over_idx:
                continue  # over：不生成 LocalOrder
            final_amt = amt
            if i in mismatch_idx:
                # 金额差：±(1..500) 分，方向确定性
                delta = rng.randint(1, 500)
                final_amt = amt + delta if (i % 2 == 0) else amt - delta
                if final_amt <= 0:
                    final_amt = amt + delta
            localorder_rows.append((mc, d, ono, final_amt, LocalOrder.STATUS_PAID))

        # under：500 条 paid 订单号不在账单里（新号段）
        under_orders = []
        for k in range(500):
            mc = PRODUCTION_MERCHANTS[k % 3][0]
            d = bill_dates[k % BILL_DAYS]
            ono = f"{mc}-{d.strftime('%Y%m%d')}-U{k:05d}"
            amt = rng.randint(100, 500000)
            localorder_rows.append((mc, d, ono, amt, LocalOrder.STATUS_PAID))
            under_orders.append((mc, d, ono, amt))

        # refunded：500 条（不参与比对，新号段）
        for k in range(500):
            mc = PRODUCTION_MERCHANTS[k % 3][0]
            d = bill_dates[k % BILL_DAYS]
            ono = f"{mc}-{d.strftime('%Y%m%d')}-R{k:05d}"
            amt = rng.randint(100, 500000)
            localorder_rows.append((mc, d, ono, amt, LocalOrder.STATUS_REFUNDED))

        LocalOrder.objects.bulk_create(
            [
                LocalOrder(
                    merchant=merchants[mc],
                    order_date=d,
                    order_no=ono,
                    amount_cents=amt,
                    status=st,
                )
                for (mc, d, ono, amt, st) in localorder_rows
            ],
            batch_size=2000,
        )

        # ---- 沙盒商户 LocalOrder（d 组受控台账） -----------------------------
        sandbox_orders = [
            ("v-m01", SANDBOX_DATE, "vlocal-1", 10000, LocalOrder.STATUS_PAID),
            ("v-m01", SANDBOX_DATE, "vlocal-2", 20000, LocalOrder.STATUS_PAID),
            ("v-m01", SANDBOX_DATE, "vlocal-3", 30000, LocalOrder.STATUS_PAID),
            ("v-m01", SANDBOX_DATE, "vlocal-4", 40000, LocalOrder.STATUS_REFUNDED),
            ("v-m02", SANDBOX_DATE, "vlocal-a", 50000, LocalOrder.STATUS_PAID),
            ("v-m02", SANDBOX_DATE, "vlocal-b", 60000, LocalOrder.STATUS_PAID),
            ("v-m03", SANDBOX_DATE, "vlocal-x", 70000, LocalOrder.STATUS_PAID),
        ]
        LocalOrder.objects.bulk_create(
            [
                LocalOrder(
                    merchant=merchants[mc],
                    order_date=d,
                    order_no=ono,
                    amount_cents=amt,
                    status=st,
                )
                for (mc, d, ono, amt, st) in sandbox_orders
            ]
        )

        # ---- preset 差错 1500 行（与 §3.4 算法推导自洽） ----------------------
        disc_rows = []
        # over：400 条账单明细无本地 paid 订单
        for i in sorted(over_idx):
            mc, d, ono, amt, fee = billline_rows[i]
            disc_rows.append(
                Discrepancy(
                    merchant=merchants[mc],
                    bill_date=d,
                    kind=Discrepancy.KIND_OVER,
                    channel_order_no=ono,
                    local_order_no="",
                    channel_amount_cents=amt,
                    local_amount_cents=None,
                    diff_cents=amt,
                )
            )
        # under：500 条本地 paid 订单无账单明细
        for (mc, d, ono, amt) in under_orders:
            disc_rows.append(
                Discrepancy(
                    merchant=merchants[mc],
                    bill_date=d,
                    kind=Discrepancy.KIND_UNDER,
                    channel_order_no="",
                    local_order_no=ono,
                    channel_amount_cents=None,
                    local_amount_cents=amt,
                    diff_cents=-amt,
                )
            )
        # amount_mismatch：600 条两侧都有但金额不等
        local_amt_by_order = {lon: lamt for (lmc, ld, lon, lamt, lst) in localorder_rows}
        for i in sorted(mismatch_idx):
            mc, d, ono, amt, fee = billline_rows[i]
            local_amt = local_amt_by_order.get(ono)
            disc_rows.append(
                Discrepancy(
                    merchant=merchants[mc],
                    bill_date=d,
                    kind=Discrepancy.KIND_MISMATCH,
                    channel_order_no=ono,
                    local_order_no=ono,
                    channel_amount_cents=amt,
                    local_amount_cents=local_amt,
                    diff_cents=amt - (local_amt or 0),
                )
            )
        # status：80% open / 20% resolved（确定性）
        rng.shuffle(disc_rows)
        for k, drow in enumerate(disc_rows):
            drow.status = (
                Discrepancy.STATUS_OPEN if k % 5 != 0 else Discrepancy.STATUS_RESOLVED
            )
        Discrepancy.objects.bulk_create(disc_rows, batch_size=2000)

        self._print_fingerprint(seed, merchants)

    def _print_fingerprint(self, seed, merchants):
        """输出 seed.json 指纹（计数 + 聚合 sha256），两次运行须逐字节一致。"""
        counts = {
            "merchants": Merchant.objects.count(),
            "bill_tasks": BillTask.objects.count(),
            "import_batches": ImportBatch.objects.count(),
            "bill_lines": BillLine.objects.count(),
            "local_orders": LocalOrder.objects.count(),
            "local_orders_paid": LocalOrder.objects.filter(
                status=LocalOrder.STATUS_PAID
            ).count(),
            "local_orders_refunded": LocalOrder.objects.filter(
                status=LocalOrder.STATUS_REFUNDED
            ).count(),
            "discrepancies": Discrepancy.objects.count(),
            "discrepancies_over": Discrepancy.objects.filter(
                kind=Discrepancy.KIND_OVER
            ).count(),
            "discrepancies_under": Discrepancy.objects.filter(
                kind=Discrepancy.KIND_UNDER
            ).count(),
            "discrepancies_mismatch": Discrepancy.objects.filter(
                kind=Discrepancy.KIND_MISMATCH
            ).count(),
            "dead_jobs": DeadJob.objects.count(),
        }
        h_tok = hashlib.sha256()
        for code in sorted(merchants):
            h_tok.update(f"{code}:{merchant_token(code, seed)}\n".encode())
        h_line = hashlib.sha256()
        for mc, d, ono, amt, fee in BillLine.objects.order_by("id").values_list(
            "task__merchant__code", "task__bill_date", "channel_order_no", "amount_cents", "fee_cents"
        ):
            h_line.update(f"{mc}|{d}|{ono}:{amt}:{fee}\n".encode())
        h_local = hashlib.sha256()
        for mc, d, ono, amt, st in LocalOrder.objects.order_by("id").values_list(
            "merchant__code", "order_date", "order_no", "amount_cents", "status"
        ):
            h_local.update(f"{mc}|{d}|{ono}:{amt}:{st}\n".encode())
        h_disc = hashlib.sha256()
        for mc, d, kind, cono, lono, ca, la, diff in Discrepancy.objects.order_by("id").values_list(
            "merchant__code", "bill_date", "kind", "channel_order_no", "local_order_no",
            "channel_amount_cents", "local_amount_cents", "diff_cents",
        ):
            h_disc.update(f"{mc}|{d}|{kind}|{cono}|{lono}:{ca}:{la}:{diff}\n".encode())
        fingerprint = {
            "seed": seed,
            "counts": counts,
            "tokens_sha256": h_tok.hexdigest(),
            "bill_lines_sha256": h_line.hexdigest(),
            "local_orders_sha256": h_local.hexdigest(),
            "discrepancies_sha256": h_disc.hexdigest(),
        }
        self.stdout.write(json.dumps(fingerprint, ensure_ascii=False, sort_keys=True))
