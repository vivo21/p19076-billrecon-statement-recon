/**
 * 04 导入幂等（i 组，5 例）。
 *
 * 缺陷锚（基线红、solution/alt 绿）：i1 重复导入幂等（D6）、i2 并发导入去重
 * （D6，evade-2 红）、i3 坏行修复后重试（D7/D8 联动）、i4 未就绪任务拒绝
 * （D8）。i5 测试有 paid 台账时的并发重复导入，BillLine 与 Discrepancy 都只能有一份。
 * i1/i2 的物理收口是 BillLine 的 (task, channel_order_no) 唯一约束
 * （solution/alt migration 0002）；差错幂等收口是 Discrepancy 的导入唯一键（0003）。
 */
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  DATE_D86,
  PAST_DATE,
  PAST_DATE2,
  SANDBOX_DATE,
  api,
  applyBill,
  channelCtl,
  db,
  expectStatus,
  importBill,
  pollUntilReady,
  sqlOne,
} from "./harness.mts";

describe("i 组·导入幂等", () => {
  let pool: ReturnType<typeof db>;

  beforeAll(() => {
    pool = db();
  });
  afterAll(async () => {
    await pool?.end();
    await channelCtl("/channel/__reset").catch(() => undefined);
  });

  it("i1 同任务重复导入 → 第二次幂等命中，明细不翻倍（D6：基线红）", async () => {
    const r1 = await applyBill("v-m02", DATE_D86);
    expectStatus(r1, 202, "i1 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("v-m02", tid);
    expectStatus(p, 200, "i1 poll");
    const url = (p.json() as { download_url: string }).download_url;
    const rowCount = (p.json() as { row_count: number }).row_count;
    const md5 = (p.json() as { md5: string }).md5;

    const first = await importBill("v-m02", tid, url);
    expectStatus(first, 200, "i1 首次 import");
    const fbody = first.json() as {
      imported_rows: number;
      total_rows?: number;
      md5?: string;
      count_ok?: boolean;
    };
    expect(fbody.imported_rows).toBe(rowCount);
    expect(fbody.total_rows).toBe(rowCount);
    expect(fbody.md5).toBe(md5);
    expect(fbody.count_ok).toBe(true);

    const second = await importBill("v-m02", tid, url);
    expectStatus(second, 200, "i1 二次 import");
    const sbody = second.json() as {
      idempotent?: boolean;
      imported_rows: number;
      total_rows?: number;
      md5?: string;
      count_ok?: boolean;
    };
    expect(sbody.idempotent).toBe(true);
    expect(sbody.imported_rows).toBe(rowCount);
    expect(sbody.total_rows).toBe(rowCount);
    expect(sbody.md5).toBe(md5);
    expect(sbody.count_ok).toBe(true);

    const n = await sqlOne(
      pool,
      `SELECT count(*)::int AS n FROM reconapp_billline bl
         JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1`,
      [tid],
    );
    expect(n).toBe(rowCount); // 不翻倍
  });

  it("i2 并发重复导入 → 明细恰一份（D6：基线/evade-2 红）", async () => {
    const r1 = await applyBill("v-m01", PAST_DATE);
    expectStatus(r1, 202, "i2 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("v-m01", tid);
    expectStatus(p, 200, "i2 poll");
    const url = (p.json() as { download_url: string }).download_url;
    const rowCount = (p.json() as { row_count: number }).row_count;

    const [a, b] = await Promise.all([
      importBill("v-m01", tid, url),
      importBill("v-m01", tid, url),
    ]);
    expectStatus(a, 200, "i2 并发 A");
    expectStatus(b, 200, "i2 并发 B");

    const n = await sqlOne(
      pool,
      `SELECT count(*)::int AS n FROM reconapp_billline bl
         JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1`,
      [tid],
    );
    expect(n).toBe(rowCount); // 唯一约束收口：并发也只落一份
  });

  it("i3 坏行整单回滚后修复重试 → 成功（D7/D8：基线红）", async () => {
    // 第一轮：注入含坏行的文件 → 导入必须整单回滚
    await channelCtl("/channel/__inject", {
      body: {
        mode: "custom_rows",
        merchant_code: "m03",
        bill_date: PAST_DATE2,
        rows: [
          { order_no: "retry-1", amount_cents: 100 },
          { order_no: "retry-2", amount_cents: -1 }, // 坏行
        ],
      },
    });
    const r1 = await applyBill("m03", PAST_DATE2);
    expectStatus(r1, 202, "i3 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("m03", tid);
    expectStatus(p, 200, "i3 poll");

    const bad = await importBill("m03", tid);
    expect(bad.status).toBe(422);
    expect((bad.json() as { code: string }).code).toBe("invalid_rows");

    // 第二轮：渠道修复文件（2 条好行）→ 重新轮询刷新 → 导入成功
    await channelCtl("/channel/__inject", {
      body: {
        mode: "custom_rows",
        merchant_code: "m03",
        bill_date: PAST_DATE2,
        rows: [
          { order_no: "retry-1", amount_cents: 100 },
          { order_no: "retry-3", amount_cents: 300 },
        ],
      },
    });
    const p2 = await pollUntilReady("m03", tid);
    expectStatus(p2, 200, "i3 二次 poll");
    expect((p2.json() as { row_count: number }).row_count).toBe(2);

    const ok = await importBill("m03", tid);
    expectStatus(ok, 200, "i3 修复后 import");
    expect((ok.json() as { imported_rows: number }).imported_rows).toBe(2);

    const n = await sqlOne(
      pool,
      `SELECT count(*)::int AS n FROM reconapp_billline bl
         JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1`,
      [tid],
    );
    expect(n).toBe(2); // 第一轮 0 行 + 第二轮 2 行，无翻倍
  });

  it("i4 未就绪任务导入 → 409 task_not_ready（D8：基线红）", async () => {
    const r1 = await applyBill("m01", PAST_DATE2);
    expectStatus(r1, 202, "i4 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("m01", tid);
    expectStatus(p, 200, "i4 poll");
    const url = (p.json() as { download_url: string }).download_url;

    // 受控场景：把任务状态拨回 pending（模拟未就绪），带地址强导
    await pool.query(`UPDATE reconapp_billtask SET status = 'pending' WHERE task_id = $1`, [tid]);
    const r = await api("POST", `/api/bills/${tid}/import`, {
      code: "m01",
      body: { download_url: url },
    });
    expect(r.status).toBe(409);
    expect((r.json() as { code: string }).code).toBe("task_not_ready");
  });

  it("i5 有 paid 台账时并发重复导入：BillLine 与 Discrepancy 都恰一份", async () => {
    // v-m02 × D（TODAY）有 paid 台账：vlocal-a=50000、vlocal-b=60000。
    await channelCtl("/channel/__inject", {
      body: {
        mode: "custom_rows",
        merchant_code: "v-m02",
        bill_date: SANDBOX_DATE,
        rows: [
          { order_no: "vlocal-b", amount_cents: 55000 },
          { order_no: "vlocal-9", amount_cents: 12345 },
        ],
      },
    });
    const r1 = await applyBill("v-m02", SANDBOX_DATE);
    expectStatus(r1, 202, "i5 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("v-m02", tid);
    expectStatus(p, 200, "i5 poll");
    const url = (p.json() as { download_url: string }).download_url;

    const [a, b] = await Promise.all([
      importBill("v-m02", tid, url),
      importBill("v-m02", tid, url),
    ]);
    expectStatus(a, 200, "i5 并发 A");
    expectStatus(b, 200, "i5 并发 B");

    const lines = await sqlOne(
      pool,
      `SELECT count(*)::int AS n FROM reconapp_billline bl
         JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1`,
      [tid],
    );
    expect(lines).toBe(2);

    const rows = await pool.query(
      `SELECT kind, count(*)::int AS n FROM reconapp_discrepancy
        WHERE merchant_id = (SELECT id FROM reconapp_merchant WHERE code = 'v-m02')
          AND bill_date = $1
        GROUP BY kind ORDER BY kind`,
      [SANDBOX_DATE],
    );
    const byKind = Object.fromEntries(rows.rows.map((r) => [r.kind, r.n]));
    expect(byKind.over).toBe(1);
    expect(byKind.amount_mismatch).toBe(1);
    expect(byKind.under).toBe(1);
    const total = await sqlOne(
      pool,
      `SELECT count(*)::int AS n FROM reconapp_discrepancy
        WHERE merchant_id = (SELECT id FROM reconapp_merchant WHERE code = 'v-m02')
          AND bill_date = $1`,
      [SANDBOX_DATE],
    );
    expect(total).toBe(3);
  });
});
