"""solution vs alt 判分后状态逐行对拍（归一化后比较）。

背景：dump_state.py 旧版用随机 task_id 做聚合键，两轮运行键必然不同但内容
应一致。本脚本把两种格式的 dump 都归一化成「(商户id, 账期) → 聚合值/订单号
校验和」再比较，差异即真实的行为差异。

用法：.venv/Scripts/python.exe scripts/compare_state.py <a.json> <b.json>
退出码：0 = 完全一致；1 = 有差异（打印前若干条）。
"""
import json
import sys


def normalize(payload: dict) -> dict:
    """把 billline_agg / billline_order_sig 归一化成 (merchant_id, bill_date) 键。"""
    agg = {}
    for row in payload["billline_agg"]:
        if len(row) == 6:  # 旧格式：[task_id, merchant_id, bill_date, n, amt, fee]
            _task_id, mid, date, n, amt, fee = row
        else:  # 新格式：[merchant_id, bill_date, n, amt, fee]
            mid, date, n, amt, fee = row
        key = f"{mid}@{date}"
        if key in agg:
            raise SystemExit(f"归一化冲突：同一 (商户, 账期) 出现多行: {key}")
        agg[key] = [n, amt, fee]

    sigs = {}
    # 旧格式 sigs 以 task_id 为键：用 agg 原始行建 task_id → mkey 映射
    id2key = {}
    for row in payload["billline_agg"]:
        if len(row) == 6:
            id2key[row[0]] = f"{row[1]}@{row[2]}"
    for k, v in payload["billline_order_sig"].items():
        sigs[id2key.get(k, k)] = v

    return {
        "discrepancy_count": payload["discrepancy_rows"],
        "discrepancy": payload["discrepancy"],
        "billline_task_count": payload["billline_tasks"],
        "billline_agg": agg,
        "billline_order_sig": sigs,
    }


def main(a_path: str, b_path: str):
    with open(a_path, encoding="utf-8") as f:
        a = normalize(json.load(f))
    with open(b_path, encoding="utf-8") as f:
        b = normalize(json.load(f))

    diffs = []
    if a["discrepancy_count"] != b["discrepancy_count"]:
        diffs.append(f"差错行数: {a['discrepancy_count']} vs {b['discrepancy_count']}")
    if a["discrepancy"] != b["discrepancy"]:
        for i, (ra, rb) in enumerate(zip(a["discrepancy"], b["discrepancy"])):
            if ra != rb:
                diffs.append(f"差错第 {i} 行: {ra} vs {rb}")
                break
        else:
            diffs.append("差错行数相同但逐行不齐（长度差）")
    if a["billline_task_count"] != b["billline_task_count"]:
        diffs.append(f"明细任务数: {a['billline_task_count']} vs {b['billline_task_count']}")
    if a["billline_agg"] != b["billline_agg"]:
        for k in sorted(set(a["billline_agg"]) | set(b["billline_agg"])):
            if a["billline_agg"].get(k) != b["billline_agg"].get(k):
                diffs.append(f"明细聚合 {k}: {a['billline_agg'].get(k)} vs {b['billline_agg'].get(k)}")
    if a["billline_order_sig"] != b["billline_order_sig"]:
        for k in sorted(set(a["billline_order_sig"]) | set(b["billline_order_sig"])):
            if a["billline_order_sig"].get(k) != b["billline_order_sig"].get(k):
                diffs.append(f"订单号校验和 {k}: {a['billline_order_sig'].get(k)} vs {b['billline_order_sig'].get(k)}")

    if diffs:
        print(f"DIFF ({len(diffs)} 处):")
        for d in diffs[:20]:
            print(" -", d)
        sys.exit(1)
    print(
        "IDENTICAL: 差错 {n} 行逐行相等；明细 {m} 任务（行数/金额和/手续费和/订单号序列校验和）全等".format(
            n=a["discrepancy_count"], m=a["billline_task_count"]
        )
    )


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])