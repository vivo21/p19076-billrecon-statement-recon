/**
 * 01 申请与轮询（a 组，8 例）。
 *
 * 绿锚（六分支一致）：a2 生成中 202+Retry-After、a3 ready 返回地址与过期时间。
 * 缺陷锚（基线红、solution/alt 绿）：a1 申请幂等（D1）、a4 链接过期拦截（D2）、
 * a5/a6 日期范围校验（D3）；a7 本机时钟过期前置校验（D2）；
 * a8 鉴权与商户隔离（回归）。
 */
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  APP_BASE,
  DATE_D86,
  DATE_D89,
  DATE_D90,
  DATE_D91,
  FUTURE_DATE,
  PAST_DATE,
  SANDBOX_DATE,
  TOO_OLD_DATE,
  api,
  applyBill,
  channelCtl,
  db,
  expectStatus,
  pollUntilReady,
  rawRequest,
  sqlOne,
  type RawResponse,
} from "./harness.mts";

describe("a 组·申请与轮询", () => {
  let pool: ReturnType<typeof db>;

  beforeAll(() => {
    pool = db();
  });
  afterAll(async () => {
    await pool?.end();
    await channelCtl("/channel/__reset").catch(() => undefined);
  });

  it("a1 重复申请同一（商户，账期）→ 同一 task_id（幂等，D1）", async () => {
    const r1 = await applyBill("m02", SANDBOX_DATE);
    expectStatus(r1, 202, "a1 首次 apply");
    const tid1 = (r1.json() as { task_id: string }).task_id;
    const r2 = await applyBill("m02", SANDBOX_DATE);
    // 参考解：幂等命中返回旧任务（200 + 同 task_id）；基线：落新行 → 不同 task_id（红）。
    expect(r2.status).toBe(200);
    expect((r2.json() as { task_id: string }).task_id).toBe(tid1);
    expect((r2.json() as { idempotent: boolean }).idempotent).toBe(true);
    // DB 侧物理收口：同（商户，账期）至多一条任务
    const n = await pool.query(
      `SELECT count(*)::int AS n FROM reconapp_billtask t
         JOIN reconapp_merchant m ON m.id = t.merchant_id
        WHERE m.code = 'm02' AND t.bill_date = $1`,
      [SANDBOX_DATE],
    );
    expect(n.rows[0].n).toBe(1);
  });

  it("a2 生成中轮询：apply 202+Retry-After，poll generating→ready（绿锚）", async () => {
    await channelCtl("/channel/__inject", { body: { mode: "slow_generate", times: 1 } });
    try {
      const r1 = await applyBill("m01", SANDBOX_DATE);
      expectStatus(r1, 202, "a2 apply 生成中");
      expect(r1.headers["retry-after"]).toBe("2");
      expect((r1.json() as { status: string }).status).toBe("generating");
      const tid = (r1.json() as { task_id: string }).task_id;

      // 首次 poll：桩仍 generating（slow_generate 生效）
      const p1 = await api("GET", `/api/bills/${tid}`, { code: "m01" });
      expectStatus(p1, 202, "a2 首次 poll");
      expect((p1.json() as { status: string }).status).toBe("generating");

      // 二次 poll：ready → 200 + 完整字段
      const p2 = await pollUntilReady("m01", tid);
      expectStatus(p2, 200, "a2 二次 poll");
      const body = p2.json() as Record<string, unknown>;
      expect(body.status).toBe("ready");
      expect(typeof body.download_url).toBe("string");
      expect(typeof body.md5).toBe("string");
      expect(typeof body.row_count).toBe("number");
    } finally {
      await channelCtl("/channel/__reset").catch(() => undefined);
    }
  });

  it("a3 ready 返回下载地址、过期时间与摘要（绿锚）", async () => {
    const r1 = await applyBill("m03", SANDBOX_DATE);
    expectStatus(r1, 202, "a3 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("m03", tid);
    expectStatus(p, 200, "a3 poll");
    const body = p.json() as {
      download_url: string;
      expires_at: string;
      md5: string;
      row_count: number;
    };
    expect(body.download_url).toContain("/channel/v1/bills/file/");
    expect(body.download_url).toContain("expires=");
    expect(body.download_url).toContain("token=");
    expect(body.expires_at).toMatch(/^\d{4}-\d{2}-\d{2}T/);
    expect(body.md5).toMatch(/^[0-9a-f]{32}$/);
    expect(body.row_count).toBeGreaterThan(0);
  });

  it("a4 过期下载链接在本地拦截（D2：基线放行 → 红）", async () => {
    const r1 = await applyBill("m01", PAST_DATE);
    expectStatus(r1, 202, "a4 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("m01", tid);
    expectStatus(p, 200, "a4 poll");
    const url = (p.json() as { download_url: string }).download_url;
    // 拨钟 600s > 链接有效期 300s：参考解解析 expires 本地拒绝（409）；
    // 基线不校验 → 发起下载 → 桩 403 → 502（红）。
    await channelCtl("/channel/__clock", { body: { offset: 600 } });
    try {
      const r = await api("POST", `/api/bills/${tid}/import`, {
        code: "m01",
        body: { download_url: url },
      });
      expect(r.status).toBe(409);
      expect((r.json() as { code: string }).code).toBe("link_expired");
    } finally {
      await channelCtl("/channel/__clock", { body: { offset: 0 } });
    }
  });

  it("a5 未来日期与超 90 天回溯 → 422（D3：基线只拦格式 → 红）", async () => {
    const future = await api("POST", "/api/bills/apply", {
      code: "m01",
      body: { bill_date: FUTURE_DATE },
    });
    expect(future.status).toBe(422);
    expect((future.json() as { code: string }).code).toBe("invalid_date");

    const tooOld = await api("POST", "/api/bills/apply", {
      code: "m01",
      body: { bill_date: TOO_OLD_DATE }, // 回溯 120 天 > 90
    });
    expect(tooOld.status).toBe(422);
    expect((tooOld.json() as { code: string }).code).toBe("invalid_date");
  });

  it("a6 账期边界：D-90 允许；D-91、空串、非法格式、非字符串 → 422 invalid_date", async () => {
    const ok = await api("POST", "/api/bills/apply", {
      code: "m03",
      body: { bill_date: DATE_D90 },
    });
    expectStatus(ok, 202, "a6 D-90 允许");

    const badDates: unknown[] = [DATE_D91, "", "2026/12/29", "2026-02-30", null, 20261229];
    for (const bad of badDates) {
      const r = await api("POST", "/api/bills/apply", {
        code: "m03",
        body: { bill_date: bad },
      });
      expect(r.status).toBe(422);
      expect((r.json() as { code: string }).code).toBe("invalid_date");
    }
  });

  it("a7 本机时钟过期：import 前置校验 expires → 409 link_expired，不发起下载、0 行落库", async () => {
    const r1 = await applyBill("m02", DATE_D89);
    expectStatus(r1, 202, "a7 apply");
    const tid = (r1.json() as { task_id: string }).task_id;
    const p = await pollUntilReady("m02", tid);
    expectStatus(p, 200, "a7 poll");
    const badUrl = `${APP_BASE}/not-a-channel?expires=1&token=deadbeef`;
    const r = await api("POST", `/api/bills/${tid}/import`, {
      code: "m02",
      body: { download_url: badUrl },
    });
    expect(r.status).toBe(409);
    expect((r.json() as { code: string }).code).toBe("link_expired");
    const st = await sqlOne(
      pool,
      `SELECT status FROM reconapp_billtask WHERE task_id = $1`,
      [tid],
    );
    expect(st).toBe("ready");
    const n = await sqlOne(
      pool,
      `SELECT count(*)::int AS n FROM reconapp_billline bl
         JOIN reconapp_billtask t ON t.id = bl.task_id WHERE t.task_id = $1`,
      [tid],
    );
    expect(n).toBe(0);
  });

  it("a8 鉴权与商户隔离：无令牌 401、跨商户 404、本人 200", async () => {
    const r1 = await applyBill("m03", DATE_D86);
    expectStatus(r1, 202, "a8 apply");
    const tid = (r1.json() as { task_id: string }).task_id;

    const noAuth = await rawRequest(`${APP_BASE}/api/bills/${tid}`, { method: "GET" });
    expect(noAuth.status).toBe(401);
    expect((noAuth.json() as { code: string }).code).toBe("unauthenticated");

    const cross = await api("GET", `/api/bills/${tid}`, { code: "m01" });
    expect(cross.status).toBe(404);
    expect((cross.json() as { code: string }).code).toBe("task_not_found");

    const own = await api("GET", `/api/bills/${tid}`, { code: "m03" });
    expect(own.status).toBe(200);

    const applyNoAuth = await api("POST", "/api/bills/apply", {
      body: { bill_date: DATE_D86 },
    });
    expect(applyNoAuth.status).toBe(401);
  });
});
