// @vitest-environment jsdom
/**
 * 05 差错、重试死信与查询导出（d+q 组，9 例）。
 *
 * 缺陷锚（基线红、solution/alt 绿）：d1–d3 差错比对（D9）、d4 429 重试语义
 * （D10）、d5 死信落库与重排（D10）、q1 查询 N+1（D11）。
 * 绿锚（六分支一致）：q2 CSV 导出格式、q3 前端渲染（jsdom 直测 app.js）。
 *
 * d1–d3 共享一次受控导入（beforeAll）：v-m01 × SANDBOX_DATE（运行日）注入 3 行账单，
 * 对照 seed 的本地台账（vlocal-1/2/3 paid + vlocal-4 refunded）。
 */
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  Q2_DATE,
  SANDBOX_DATE,
  SANDBOX_DATE2,
  api,
  applyBill,
  channelCtl,
  db,
  expectStatus,
  importBill,
  pollUntilReady,
  sqlOne,
} from "./harness.mts";
import { renderDiscrepancies } from "../web/src/app.js";

const CSV_HEADER =
  "id,merchant_code,bill_date,kind,channel_order_no,local_order_no,channel_amount_cents,local_amount_cents,diff_cents,status";

describe("d+q 组·差错比对、重试死信、查询导出", () => {
  let pool: ReturnType<typeof db>;
  let taskId: string;

  beforeAll(async () => {
    pool = db();
    // 受控导入：v-m01 × SANDBOX_DATE，注入 3 行（1 匹配 / 1 金额不符 / 1 长款）
    await channelCtl("/channel/__reset").catch(() => undefined);
    await channelCtl("/channel/__inject", {
      body: {
        mode: "custom_rows",
        merchant_code: "v-m01",
        bill_date: SANDBOX_DATE,
        rows: [
          { order_no: "vlocal-1", amount_cents: 10000 },
          { order_no: "vlocal-2", amount_cents: 15000 },
          { order_no: "vlocal-9", amount_cents: 12345 },
        ],
      },
    });
    const r1 = await applyBill("v-m01", SANDBOX_DATE);
    expectStatus(r1, 202, "d 组 apply");
    taskId = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("v-m01", taskId);
    expectStatus(p, 200, "d 组 poll");
    const imp = await importBill("v-m01", taskId);
    expectStatus(imp, 200, "d 组 import");
  });

  afterAll(async () => {
    await pool?.end();
    await channelCtl("/channel/__reset").catch(() => undefined);
  });

  it("d1 导入后差错表落行：over/mismatch/under 各 1（D9：基线红）", async () => {
    const rows = await pool.query(
      `SELECT kind, count(*)::int AS n FROM reconapp_discrepancy
        WHERE merchant_id = (SELECT id FROM reconapp_merchant WHERE code = 'v-m01')
          AND bill_date = '${SANDBOX_DATE}'
        GROUP BY kind ORDER BY kind`,
    );
    const byKind = Object.fromEntries(rows.rows.map((r) => [r.kind, r.n]));
    expect(byKind.over).toBe(1);
    expect(byKind.amount_mismatch).toBe(1);
    expect(byKind.under).toBe(1);
  });

  it("d2 差错判定规则：diff 带符号、单侧字段置空（D9：基线红）", async () => {
    const rows = await pool.query(
      `SELECT kind, channel_order_no, local_order_no,
              channel_amount_cents::text AS ca, local_amount_cents::text AS la,
              diff_cents::text AS diff
         FROM reconapp_discrepancy
        WHERE merchant_id = (SELECT id FROM reconapp_merchant WHERE code = 'v-m01')
          AND bill_date = '${SANDBOX_DATE}'
        ORDER BY kind`,
    );
    const byKind = Object.fromEntries(rows.rows.map((r) => [r.kind, r]));
    // 金额不符：渠道 15000 vs 本地 20000 → diff = -5000（渠道 − 本地）
    expect(byKind.amount_mismatch.channel_order_no).toBe("vlocal-2");
    expect(byKind.amount_mismatch.local_order_no).toBe("vlocal-2");
    expect(byKind.amount_mismatch.ca).toBe("15000");
    expect(byKind.amount_mismatch.la).toBe("20000");
    expect(byKind.amount_mismatch.diff).toBe("-5000");
    // 长款：渠道有、本地无 → local 置空，diff = 渠道金额
    expect(byKind.over.channel_order_no).toBe("vlocal-9");
    expect(byKind.over.local_order_no).toBe("");
    expect(byKind.over.ca).toBe("12345");
    expect(byKind.over.la).toBeNull();
    expect(byKind.over.diff).toBe("12345");
    // 短款：本地有、渠道无 → channel 置空，diff = -本地金额
    expect(byKind.under.channel_order_no).toBe("");
    expect(byKind.under.local_order_no).toBe("vlocal-3");
    expect(byKind.under.ca).toBeNull();
    expect(byKind.under.la).toBe("30000");
    expect(byKind.under.diff).toBe("-30000");
  });

  it("d3 refunded 订单不参与比对（D9：基线红）", async () => {
    // 阳性对照：比对确实跑了（产出 3 行）。否则基线差错表全空，
    // 「refunded 不进差错」会空洞成立（vacuous pass），测不到 D9。
    const total = await sqlOne(
      pool,
      `SELECT count(*)::int AS n FROM reconapp_discrepancy
        WHERE merchant_id = (SELECT id FROM reconapp_merchant WHERE code = 'v-m01')
          AND bill_date = '${SANDBOX_DATE}'`,
    );
    expect(total).toBe(3);
    const n = await sqlOne(
      pool,
      `SELECT count(*)::int AS n FROM reconapp_discrepancy
        WHERE merchant_id = (SELECT id FROM reconapp_merchant WHERE code = 'v-m01')
          AND bill_date = '${SANDBOX_DATE}'
          AND (local_order_no = 'vlocal-4' OR channel_order_no = 'vlocal-4')`,
    );
    expect(n).toBe(0); // vlocal-4 是 refunded，不进差错
  });

  it("d4 渠道 429 → sync 返回 429 + Retry-After（D10：基线 502 → 红）", async () => {
    const r1 = await applyBill("v-m01", SANDBOX_DATE2);
    expectStatus(r1, 202, "d4 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    await channelCtl("/channel/__inject", {
      body: { mode: "429", times: 1, target: "poll" },
    });
    try {
      const r = await api("POST", `/api/bills/${tid}/sync`, { code: "v-m01" });
      expect(r.status).toBe(429);
      expect(r.headers["retry-after"]).toBeDefined();
      expect((r.json() as { code: string }).code).toBe("rate_limited");
      const attempts = await sqlOne(
        pool,
        `SELECT attempts FROM reconapp_billtask WHERE task_id = $1`,
        [tid],
      );
      expect(Number(attempts)).toBe(0);
    } finally {
      await channelCtl("/channel/__reset").catch(() => undefined);
    }
  });

  it("d5 连续 5 次 5xx → 死信落库 + 重排清零（D10：基线不落死信 → 红）", async () => {
    const r1 = await applyBill("v-m02", SANDBOX_DATE2);
    expectStatus(r1, 202, "d5 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    await channelCtl("/channel/__inject", {
      body: { mode: "500", times: 6, target: "poll" },
    });
    try {
      // 前 4 次：5xx 重试语义；第 5 次：达阈值入死信
      for (let i = 0; i < 4; i++) {
        const r = await api("POST", `/api/bills/${tid}/sync`, { code: "v-m02" });
        expect(r.status).toBeGreaterThanOrEqual(500);
      }
      const fifth = await api("POST", `/api/bills/${tid}/sync`, { code: "v-m02" });
      expect(fifth.status).toBe(502);
      expect((fifth.json() as { code: string }).code).toBe("dead_lettered");

      const jobs = await api("GET", "/api/jobs/dead", { code: "v-m02" });
      expectStatus(jobs, 200, "d5 死信列表");
      const jlist = (jobs.json() as { jobs: Record<string, unknown>[] }).jobs;
      expect(jlist.length).toBe(1);
      expect(jlist[0].kind).toBe("sync");
      expect(jlist[0].attempts).toBe(5);
      expect(jlist[0].max_attempts).toBe(5);

      const re = await api("POST", `/api/jobs/${jlist[0].id}/requeue`, { code: "v-m02" });
      expectStatus(re, 200, "d5 重排");
      const rbody = re.json() as { attempts: number; status: string };
      expect(rbody.attempts).toBe(0);
      expect(rbody.status).toBe("queued");
    } finally {
      await channelCtl("/channel/__reset").catch(() => undefined);
    }
  });

  it("q1 差错列表：过滤正确 + 单次查询（D11 N+1：基线红）", async () => {
    const r = await api("GET", `/api/discrepancies?bill_date=${SANDBOX_DATE}`, { code: "v-m01" });
    expectStatus(r, 200, "q1 列表");
    const body = r.json() as { count: number; discrepancies: Record<string, unknown>[] };
    expect(body.count).toBe(3);
    // select_related 一次取全：SQL 数 ≤ 2；基线逐行回查商户（N+1）→ 4（红）
    expect(Number(r.headers["x-sql-count"])).toBeLessThanOrEqual(2);
  });

  it("q2 差错 CSV 导出：表头 + 确定性排序 + LF（绿锚）", async () => {
    // 绿锚自包含：直接 SQL 插差分行（绕开导入流、独立于 D9），避免与 d1 的
    // 导入产物耦合；用独立商户/账期（v-m02 × Q2_DATE=D-3）防污染 q1，用完即删。
    const mid = await sqlOne(pool, `SELECT id::int FROM reconapp_merchant WHERE code = 'v-m02'`);
    await pool.query(
      `INSERT INTO reconapp_discrepancy
         (merchant_id, bill_date, kind, channel_order_no, local_order_no,
          channel_amount_cents, local_amount_cents, diff_cents, status, created_at)
       VALUES
         ($1, '${Q2_DATE}', 'amount_mismatch', 'q2-c1', 'q2-c1', 15000, 20000, -5000, 'open', now()),
         ($1, '${Q2_DATE}', 'over',            'q2-c9', '',       12345, NULL,   12345, 'open', now()),
         ($1, '${Q2_DATE}', 'under',           '',       'q2-l3', NULL,   30000, -30000, 'open', now())`,
      [mid],
    );
    try {
      const r = await api("GET", `/api/discrepancies/export.csv?bill_date=${Q2_DATE}`, {
        code: "v-m02",
      });
      expectStatus(r, 200, "q2 导出");
      expect(r.headers["content-type"]).toContain("text/csv");
      const lines = r.text.split("\n");
      expect(lines[lines.length - 1]).toBe(""); // 末尾换行
      expect(lines.length).toBe(5); // 表头 + 3 数据 + 空尾
      expect(lines[0]).toBe(CSV_HEADER);
      // 排序契约：bill_date, kind, id → amount_mismatch < over < under
      const kinds = lines.slice(1, 4).map((l) => l.split(",")[3]);
      expect(kinds).toEqual(["amount_mismatch", "over", "under"]);
      expect(r.text).not.toContain("\r");
      // NULL 金额在 CSV 中必须输出为空串（over 的 local_amount、under 的 channel_amount）。
      const overFields = lines[2].split(",");
      expect(overFields[7]).toBe("");
      expect(overFields[8]).toBe("12345");
      const underFields = lines[3].split(",");
      expect(underFields[6]).toBe("");
      expect(underFields[8]).toBe("-30000");
    } finally {
      await pool.query(
        `DELETE FROM reconapp_discrepancy WHERE merchant_id = $1 AND bill_date = '${Q2_DATE}'`,
        [mid],
      );
    }
  });

  it("q3 前端渲染：差错表格行数与单元格（jsdom 直测 app.js，绿锚）", () => {
    const rows = [
      {
        id: 1,
        merchant_code: "v-m01",
        bill_date: SANDBOX_DATE,
        kind: "amount_mismatch",
        channel_order_no: "vlocal-2",
        local_order_no: "vlocal-2",
        channel_amount_cents: 15000,
        local_amount_cents: 20000,
        diff_cents: -5000,
        status: "open",
      },
      {
        id: 2,
        merchant_code: "v-m01",
        bill_date: SANDBOX_DATE,
        kind: "over",
        channel_order_no: "vlocal-9",
        local_order_no: "",
        channel_amount_cents: 12345,
        local_amount_cents: null,
        diff_cents: 12345,
        status: "open",
      },
      {
        id: 3,
        merchant_code: "v-m01",
        bill_date: SANDBOX_DATE,
        kind: "under",
        channel_order_no: "",
        local_order_no: "vlocal-3",
        channel_amount_cents: null,
        local_amount_cents: 30000,
        diff_cents: -30000,
        status: "open",
      },
    ];
    const container = document.createElement("div");
    const n = renderDiscrepancies(rows, container);
    expect(n).toBe(3);
    expect(container.querySelectorAll("thead th").length).toBe(10);
    const trs = container.querySelectorAll("tbody tr");
    expect(trs.length).toBe(3);
    // 单元格内容：金额不符行的渠道金额 15000、差额 -5000
    expect(trs[0].textContent).toContain("15000");
    expect(trs[0].textContent).toContain("-5000");
    // 长款行本地金额置空显示为 —
    expect(trs[1].textContent).toContain("—");
  });

  it("q4 差错列表 kind/status 组合过滤正确且 X-SQL-Count <= 2", async () => {
    const r = await api(
      "GET",
      `/api/discrepancies?bill_date=${SANDBOX_DATE}&kind=over&status=open`,
      { code: "v-m01" },
    );
    expectStatus(r, 200, "q4 kind+status 过滤");
    const body = r.json() as {
      count: number;
      discrepancies: { kind: string; status: string }[];
    };
    expect(body.count).toBe(1);
    expect(body.discrepancies.every((d) => d.kind === "over" && d.status === "open")).toBe(true);
    expect(Number(r.headers["x-sql-count"])).toBeLessThanOrEqual(2);

    const r2 = await api(
      "GET",
      `/api/discrepancies?bill_date=${SANDBOX_DATE}&kind=under`,
      { code: "v-m01" },
    );
    expectStatus(r2, 200, "q4 kind=under");
    expect((r2.json() as { count: number }).count).toBe(1);

    const r3 = await api(
      "GET",
      `/api/discrepancies?bill_date=${SANDBOX_DATE}&status=resolved`,
      { code: "v-m01" },
    );
    expectStatus(r3, 200, "q4 status=resolved");
    expect((r3.json() as { count: number }).count).toBe(0);
  });
});
