"""导出判分后 DB 的明细/差错表归一化指纹（solution vs alt 逐行对拍用）。

只取行为相关列，避开自增 id / created_at（两轮运行必然不同）：
- 差错表：全行，按 (商户, 账期, kind, 渠道单号, 本地单号) 排序；
- 明细表：按任务聚合（行数 + 金额和 + 订单号序列校验和），避免 50 万行全 dump。
用法：.venv/Scripts/python.exe scripts/dump_state.py <输出文件>
"""
import json
import sys

import psycopg

DB = "postgres://postgres:clawhunt123@127.0.0.1:5433/billrecon"


def main(out_path: str):
    with psycopg.connect(DB) as conn, conn.cursor() as cur:
        # 差错表全行（归一化列）
        cur.execute(
            """
            SELECT m.code, d.bill_date::text, d.kind, d.channel_order_no, d.local_order_no,
                   d.channel_amount_cents, d.local_amount_cents, d.diff_cents, d.status
              FROM reconapp_discrepancy d JOIN reconapp_merchant m ON m.id = d.merchant_id
             ORDER BY m.code, d.bill_date, d.kind, d.channel_order_no, d.local_order_no
            """
        )
        disc = [list(r) for r in cur.fetchall()]

        # 明细表按（商户, 账期）聚合：行数 + 金额和 + 手续费和。
        # 键用 (merchant_id, bill_date) 而非 task_id：task_id 是随机 uuid，
        # 两轮运行必然不同；D1 唯一约束保证每（商户, 账期）至多一条任务，
        # 该键与任务一一对应且跨运行确定。
        cur.execute(
            """
            SELECT t.merchant_id, t.bill_date::text,
                   count(*)::bigint AS n,
                   coalesce(sum(bl.amount_cents), 0)::bigint AS amt_sum,
                   coalesce(sum(bl.fee_cents), 0)::bigint AS fee_sum
              FROM reconapp_billline bl
              JOIN reconapp_billtask t ON t.id = bl.task_id
             GROUP BY t.merchant_id, t.bill_date
             ORDER BY t.merchant_id, t.bill_date
            """
        )
        lines = [list(r) for r in cur.fetchall()]

        # 订单号序列校验和（每任务，排序后拼接再 md5）——证明「逐行相等」而非仅计数相等
        cur.execute(
            """
            SELECT t.merchant_id::text || '@' || t.bill_date::text AS mkey,
                   md5(string_agg(bl.channel_order_no, ',' ORDER BY bl.channel_order_no)) AS order_sig
              FROM reconapp_billline bl JOIN reconapp_billtask t ON t.id = bl.task_id
             GROUP BY t.merchant_id, t.bill_date ORDER BY t.merchant_id, t.bill_date
            """
        )
        sigs = {r[0]: r[1] for r in cur.fetchall()}

    payload = {
        "discrepancy_rows": len(disc),
        "discrepancy": disc,
        "billline_tasks": len(lines),
        "billline_agg": lines,
        "billline_order_sig": sigs,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, sort_keys=True, indent=1)
    print(f"dumped -> {out_path}: discrepancies={len(disc)} billline_tasks={len(lines)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/p19076_state.json")
