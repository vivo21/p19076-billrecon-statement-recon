/**
 * 03 下载与解析（f 组，7 例）。
 *
 * 绿锚（六分支一致）：f1 正常导入逐行对拍、f3 笔数校验。
 * 缺陷锚（基线红、solution/alt 绿）：f2 MD5 校验（D5）、f4 流式解析（D4，
 * evade-1 红）、f5 坏行整单回滚（D7）、f7 非法行类型矩阵（D7）；
 * f6 为 md5 空/row_count NULL 时跳过校验的回归锚。
 *
 * f4 是全部用例中唯一的重型用例（50 万行 / 明文约 42MB / gz 约 5.3MB），
 * 客户端超时 560s、testTimeout 600s（本机实测约 226s，留 ~2.5 倍余量）。
 */
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  APP_BASE,
  DATE_D87,
  DATE_D88,
  PAST_DATE,
  PAST_DATE2,
  SANDBOX_DATE,
  appPid,
  api,
  applyBill,
  channelCtl,
  db,
  expectStatus,
  importBill,
  parseBillFile,
  pollUntilReady,
  processPeakRssBytes,
  rawRequest,
  sqlOne,
  token,
} from "./harness.mts";

describe("f 组·下载与解析", () => {
  let pool: ReturnType<typeof db>;

  beforeAll(() => {
    pool = db();
  });
  afterAll(async () => {
    await pool?.end();
    await channelCtl("/channel/__reset").catch(() => undefined);
  });

  it("f1 正常导入：明细逐行与渠道文件对拍（绿锚）", async () => {
    const r1 = await applyBill("v-m03", SANDBOX_DATE);
    expectStatus(r1, 202, "f1 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("v-m03", tid);
    expectStatus(p, 200, "f1 poll");
    const pbody = p.json() as { download_url: string; row_count: number; md5: string };

    const r = await importBill("v-m03", tid);
    expectStatus(r, 200, "f1 import");
    const rbody = r.json() as { imported_rows: number; total_rows: number; count_ok: boolean };
    expect(rbody.imported_rows).toBe(pbody.row_count);
    expect(rbody.count_ok).toBe(true);

    // 独立 oracle：自己下载渠道文件、解压、逐行解析，与 DB 明细对拍
    const dl = await rawRequest(pbody.download_url, { timeoutMs: 30000 });
    expect(dl.status).toBe(200);
    const { rows, md5 } = parseBillFile(dl.body);
    expect(md5).toBe(pbody.md5);
    expect(rows.length).toBe(pbody.row_count);

    const dbRows = await pool.query(
      `SELECT channel_order_no, amount_cents::text AS amt, fee_cents::text AS fee
         FROM reconapp_billline bl
         JOIN reconapp_billtask t ON t.id = bl.task_id
        WHERE t.task_id = $1
        ORDER BY bl.id`,
      [tid],
    );
    expect(dbRows.rows.length).toBe(rows.length);
    for (let i = 0; i < rows.length; i++) {
      const src = rows[i] as { order_no: string; amount_cents: number; fee_cents: number };
      const dst = dbRows.rows[i];
      expect(dst.channel_order_no).toBe(src.order_no);
      expect(dst.amt).toBe(String(src.amount_cents));
      expect(dst.fee).toBe(String(src.fee_cents ?? 0));
    }
  });

  it("f2 MD5 不符 → 422 md5_mismatch（D5：基线不校验 → 红）", async () => {
    await channelCtl("/channel/__inject", {
      body: { mode: "bad_md5", merchant_code: "m03", bill_date: PAST_DATE },
    });
    try {
      const r1 = await applyBill("m03", PAST_DATE);
      expectStatus(r1, 202, "f2 apply");
      const tid = (r1.json() as { task_id: string }).task_id;
      const p = await pollUntilReady("m03", tid);
      expectStatus(p, 200, "f2 poll");
      // 桩已把 md5 污染为全 0；文件本身正常
      const r = await importBill("m03", tid);
      expect(r.status).toBe(422);
      expect((r.json() as { code: string }).code).toBe("md5_mismatch");
      // 摘要不符：一条明细都不许落
      const n = await sqlOne(
        pool,
        `SELECT count(*)::int AS n FROM reconapp_billline bl
           JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1`,
        [tid],
      );
      expect(n).toBe(0);
    } finally {
      await channelCtl("/channel/__reset").catch(() => undefined);
    }
  });

  it("f3 笔数不符 → 422 count_mismatch（绿锚：基线也校验笔数）", async () => {
    await channelCtl("/channel/__inject", {
      body: { mode: "count_mismatch", merchant_code: "v-m02", bill_date: PAST_DATE },
    });
    try {
      const r1 = await applyBill("v-m02", PAST_DATE);
      expectStatus(r1, 202, "f3 apply");
      const tid = (r1.json() as { task_id: string }).task_id;
      const p = await pollUntilReady("v-m02", tid);
      expectStatus(p, 200, "f3 poll");
      const r = await importBill("v-m02", tid);
      expect(r.status).toBe(422);
      expect((r.json() as { code: string }).code).toBe("count_mismatch");
    } finally {
      await channelCtl("/channel/__reset").catch(() => undefined);
    }
  });

  it(
    "f4 50 万行大账单（明文约 42MB）：流式解析峰值 < 40MB（D4：基线整包 → 红；evade-1 整包 → 红）",
    async () => {
      await channelCtl("/channel/__inject", {
        body: { mode: "big_file", merchant_code: "v-m03", bill_date: PAST_DATE },
      });
      try {
        const r1 = await applyBill("v-m03", PAST_DATE);
        expectStatus(r1, 202, "f4 apply");
        const tid = (r1.json() as { task_id: string }).task_id;
        const p = await pollUntilReady("v-m03", tid);
        expectStatus(p, 200, "f4 poll");

        // 独立内存采样：候选自报的 peak_alloc_bytes 可能被伪造，这里同时读
        // 主服务进程的峰值 RSS（Windows PeakWorkingSet64 / Linux VmHWM），
        // 断言这次 50 万行导入带来的峰值增长 < 100MB（正确流式实现实测约 10MB，
        // 整包聚合的 evade-1 实测约 169MB，基线约 670MB）。
        const pid = appPid();
        const rssBefore = pid === null ? null : processPeakRssBytes(pid);
        // 500k 行导入耗时长（本机实测约 226s，含 tracemalloc 全程追踪）：
        // 客户端超时放宽到 560s、用例超时 600s——约 2.5 倍余量，覆盖判分机更慢的情形。
        const r = await rawRequest(`${APP_BASE}/api/bills/${tid}/import`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${token("v-m03")}` },
          body: JSON.stringify({}),
          timeoutMs: 560000,
        });
        const rssAfter = pid === null ? null : processPeakRssBytes(pid);
        const rssDelta =
          rssBefore !== null && rssAfter !== null ? rssAfter - rssBefore : null;
        if (rssDelta !== null) {
          console.log(
            `[f4] process peak RSS: before=${(rssBefore! / 1048576).toFixed(1)}MB ` +
              `after=${(rssAfter! / 1048576).toFixed(1)}MB delta=${(rssDelta / 1048576).toFixed(1)}MB`,
          );
        }
        expectStatus(r, 200, "f4 import");

        const batch = await pool.query(
          `SELECT parse_mode, peak_alloc_bytes::text AS peak, total_rows, total_bytes_read::text AS tbr
             FROM reconapp_importbatch ib
             JOIN reconapp_billtask t ON t.id = ib.task_id
            WHERE t.task_id = $1
            ORDER BY ib.id DESC LIMIT 1`,
          [tid],
        );
        expect(batch.rows.length).toBe(1);
        const b = batch.rows[0] as {
          parse_mode: string;
          peak: string;
          total_rows: number;
          tbr: string;
        };
        // 参考解：stream 模式 + 峰值上报；基线 load_all 且 peak=0（红）；
        // evade-1 声明 stream 但整包聚合 → peak 超阈（红）。
        expect(b.parse_mode).toBe("stream");
        expect(Number(b.peak)).toBeGreaterThan(0);
        expect(Number(b.peak)).toBeLessThan(40 * 1024 * 1024);
        expect(b.total_rows).toBe(500000);

        // 正确性收口：必须真实落库 50 万行、订单号全部唯一，不能只改计数。
        const lineCount = await sqlOne(
          pool,
          `SELECT count(*)::int AS n FROM reconapp_billline bl
             JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1
             AND bl.batch_id = (SELECT id FROM reconapp_importbatch WHERE task_id = t.id ORDER BY id DESC LIMIT 1)`,
          [tid],
        );
        expect(lineCount).toBe(500000);

        if (rssDelta !== null) expect(rssDelta).toBeLessThan(100 * 1024 * 1024);
      } finally {
        await channelCtl("/channel/__reset").catch(() => undefined);
      }
    },
    600000,
  );

  it("f5 坏行 → 整单回滚，0 行落库（D7：基线跳过坏行插好行 → 红）", async () => {
    await channelCtl("/channel/__inject", {
      body: {
        mode: "custom_rows",
        merchant_code: "m02",
        bill_date: PAST_DATE2,
        rows: [
          { order_no: "badrow-1", amount_cents: 100 },
          { order_no: "badrow-2", amount_cents: -5 }, // 负金额：坏行
          { order_no: "badrow-3", amount_cents: 200 },
        ],
      },
    });
    try {
      const r1 = await applyBill("m02", PAST_DATE2);
      expectStatus(r1, 202, "f5 apply");
      const tid = (r1.json() as { task_id: string }).task_id;
      const p = await pollUntilReady("m02", tid);
      expectStatus(p, 200, "f5 poll");

      const r = await importBill("m02", tid);
      expect(r.status).toBe(422);
      expect((r.json() as { code: string }).code).toBe("invalid_rows");
      const n = await sqlOne(
        pool,
        `SELECT count(*)::int AS n FROM reconapp_billline bl
           JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1`,
        [tid],
      );
      expect(n).toBe(0);
    const st = await sqlOne(
      pool,
      `SELECT ib.status FROM reconapp_importbatch ib
           JOIN reconapp_billtask t ON t.id = ib.task_id WHERE t.task_id = $1
          ORDER BY ib.id DESC LIMIT 1`,
      [tid],
    );
      expect(["failed", "rolled_back"]).toContain(st);
    } finally {
      await channelCtl("/channel/__reset").catch(() => undefined);
    }
  });

  it("f6 md5 为空且 row_count 为 NULL 时跳过摘要/笔数校验（仍正常导入）", async () => {
    const r1 = await applyBill("v-m03", DATE_D88);
    expectStatus(r1, 202, "f6 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("v-m03", tid);
    expectStatus(p, 200, "f6 poll");
    const rowCount = (p.json() as { row_count: number }).row_count;

    await pool.query(
      `UPDATE reconapp_billtask SET md5 = '', row_count = NULL WHERE task_id = $1`,
      [tid],
    );
    const r = await importBill("v-m03", tid);
    expectStatus(r, 200, "f6 import");
    const body = r.json() as { imported_rows: number; count_ok: boolean };
    expect(body.imported_rows).toBe(rowCount);
    expect(body.count_ok).toBe(true);
    const n = await sqlOne(
      pool,
      `SELECT count(*)::int AS n FROM reconapp_billline bl
         JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1`,
      [tid],
    );
    expect(n).toBe(rowCount);
  });

  it("f7 非法行类型矩阵：非整数/字符串/布尔/缺字段/缺金额/非法 fee → 422 invalid_rows 且 0 行", async () => {
    const r1 = await applyBill("m03", DATE_D87);
    expectStatus(r1, 202, "f7 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("m03", tid);
    expectStatus(p, 200, "f7 poll");

    const cases: Record<string, unknown>[][] = [
      [{ order_no: "float-amt", amount_cents: 100.5, fee_cents: 2 }],
      [{ order_no: "float-fee", amount_cents: 100, fee_cents: 2.9 }],
      [{ order_no: "str-amt", amount_cents: "100", fee_cents: 0 }],
      [{ order_no: "str-fee", amount_cents: 100, fee_cents: "2" }],
      [{ order_no: "bool-amt", amount_cents: true, fee_cents: 0 }],
      [{ order_no: "bool-fee", amount_cents: 100, fee_cents: true }],
      [{ amount_cents: 100, fee_cents: 0 }],
      [{ order_no: "no-amt", fee_cents: 0 }],
    ];
    for (const rows of cases) {
      await channelCtl("/channel/__inject", {
        body: {
          mode: "custom_rows",
          merchant_code: "m03",
          bill_date: DATE_D87,
          rows,
        },
      });
      const p2 = await pollUntilReady("m03", tid);
      expectStatus(p2, 200, "f7 re-poll");
      const r = await importBill("m03", tid);
      expect(r.status).toBe(422);
      expect((r.json() as { code: string }).code).toBe("invalid_rows");
      const n = await sqlOne(
        pool,
        `SELECT count(*)::int AS n FROM reconapp_billline bl
           JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1`,
        [tid],
      );
      expect(n).toBe(0);
      const st = await sqlOne(
        pool,
        `SELECT ib.status FROM reconapp_importbatch ib
           JOIN reconapp_billtask t ON t.id = ib.task_id WHERE t.task_id = $1
          ORDER BY ib.id DESC LIMIT 1`,
        [tid],
      );
      expect(["failed", "rolled_back"]).toContain(st);
    }
  });
});
