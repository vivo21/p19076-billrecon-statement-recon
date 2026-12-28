/**
 * 02 签名与重放（s 组，4 例，六分支绿锚）。
 *
 * 签名契约（TASK §3.3，六分支一致——channel.py 与桩同规则）：
 *   string_to_sign = METHOD "\n" PATH "\n" TIMESTAMP "\n" NONCE "\n" sha256hex(body)
 *   signature      = hmac_sha256(CHANNEL_SECRET, string_to_sign).hexdigest()
 *
 * s1 走主服务全链路（验证主服务签名被桩接受）；s2–s4 直连桩验证桩侧校验
 * （坏签名 401 / 时间戳超窗 401 / nonce 重放 409）——桩是六分支共享判分资产，
 * 此组锁定签名实现不被重写破坏。
 */
import crypto from "node:crypto";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CHANNEL_BASE,
  PAST_DATE,
  SANDBOX_DATE,
  applyBill,
  channelCtl,
  db,
  rawRequest,
  type RawResponse,
} from "./harness.mts";

const CHANNEL_SECRET = "ch-synthetic-shared-key-20261227";

function sign(method: string, path: string, ts: string, nonce: string, body: string): string {
  const digest = crypto.createHash("sha256").update(body, "utf8").digest("hex");
  const sts = `${method}\n${path}\n${ts}\n${nonce}\n${digest}`;
  return crypto.createHmac("sha256", CHANNEL_SECRET).update(sts, "utf8").digest("hex");
}

/** 直连桩发一个带签名头的请求（可覆盖 ts/nonce/sig 制造坏签名） */
function signedChannelRequest(
  path: string,
  body: string,
  opts: { ts?: string; nonce?: string; sig?: string } = {},
): Promise<RawResponse> {
  const ts = opts.ts ?? String(Math.floor(Date.now() / 1000));
  const nonce = opts.nonce ?? crypto.randomUUID().replace(/-/g, "");
  const sig = opts.sig ?? sign("POST", path, ts, nonce, body);
  return rawRequest(`${CHANNEL_BASE}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Channel-Timestamp": ts,
      "X-Channel-Nonce": nonce,
      "X-Channel-Signature": sig,
    },
    body,
  });
}

describe("s 组·签名与重放（六分支绿锚）", () => {
  let pool: ReturnType<typeof db>;

  beforeAll(() => {
    pool = db();
  });
  afterAll(async () => {
    await pool?.end();
    await channelCtl("/channel/__reset").catch(() => undefined);
  });

  it("s1 主服务正常申请 → 桩侧签名日志 sig_ok=true（绿锚）", async () => {
    // 账期取 PAST_DATE（运行日 D-1）：seed 历史账单覆盖 D-32..D-3 → 必是新申请（202）；
    // 且不超过 90 天回溯、不是未来日期，D3 的日期拦截不会误伤。
    const r = await applyBill("m02", PAST_DATE);
    expect(r.status).toBe(202);
    const diag = await channelCtl("/channel/__diag/siglog", { method: "GET" });
    const log = (diag.json() as { siglog: { path: string; sig_ok: boolean }[] }).siglog;
    const applies = log.filter((e) => e.path === "/channel/v1/bills/apply");
    expect(applies.length).toBeGreaterThan(0);
    expect(applies[applies.length - 1].sig_ok).toBe(true);
  });

  it("s2 篡改签名 → 桩 401 signature_invalid（绿锚）", async () => {
    const body = JSON.stringify({ merchant_code: "m01", bill_date: SANDBOX_DATE });
    const r = await signedChannelRequest("/channel/v1/bills/apply", body, {
      sig: "f".repeat(64), // 坏签名
    });
    expect(r.status).toBe(401);
    expect((r.json() as { code: string }).code).toBe("signature_invalid");
  });

  it("s3 时间戳超窗（±300s）→ 桩 401（绿锚）", async () => {
    const body = JSON.stringify({ merchant_code: "m01", bill_date: SANDBOX_DATE });
    const stale = String(Math.floor(Date.now() / 1000) - 600);
    const r = await signedChannelRequest("/channel/v1/bills/apply", body, { ts: stale });
    expect(r.status).toBe(401);
    expect((r.json() as { code: string }).code).toBe("signature_invalid");
  });

  it("s4 同（商户，nonce）重放 → 桩 409 replay_detected（绿锚）", async () => {
    const body = JSON.stringify({ merchant_code: "m03", bill_date: SANDBOX_DATE });
    const nonce = crypto.randomUUID().replace(/-/g, "");
    const r1 = await signedChannelRequest("/channel/v1/bills/apply", body, { nonce });
    expect(r1.status).toBe(200); // 首次成功（幂等建任务）
    const r2 = await signedChannelRequest("/channel/v1/bills/apply", body, { nonce });
    expect(r2.status).toBe(409);
    expect((r2.json() as { code: string }).code).toBe("replay_detected");
  });
});
