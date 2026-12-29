/**
 * billrecon 判分 harness（verifier 7 文件之一，兼 global-setup）：
 * - 默认导出 = 判分全局编排（清端口 → 重建库 → migrate+seed → 指纹校验
 *   → 起渠道桩 9802 + 起服务 8215），进程 exit 钩子里做收尾回收；
 * - 命名导出 = 测试公用工具（HTTP 客户端、oracle、领域辅助）。
 *
 * 端口约定：8215（主服务）/ 9802（mock-pay 桩），判分前断言空闲。
 * HTTP 客户端 agent:false——逐请求新建 TCP 连接（等价 connection: close）：
 * Node 默认 keep-alive 在半关闭连接上复用会偶发 ECONNRESET 假红
 * （p19696 实测教训），判分一律短连接。
 */
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";
import crypto from "node:crypto";
import pg from "pg";

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const REPO_ROOT = path.resolve(HERE, "..");

function buildDbUrl(): string {
  if (process.env.BILLRECON_TEST_DB_URL) return process.env.BILLRECON_TEST_DB_URL;
  const user = process.env.BILLRECON_DB_USER || "postgres";
  const pass = process.env.BILLRECON_DB_PASSWORD || "clawhunt123";
  const host = process.env.BILLRECON_DB_HOST || "127.0.0.1";
  const port = process.env.BILLRECON_DB_PORT || "5433";
  const name = process.env.BILLRECON_DB_NAME || "billrecon";
  return (
    `postgres://${encodeURIComponent(user)}:${encodeURIComponent(pass)}@${host}:${port}/` +
    encodeURIComponent(name)
  );
}
export const DB_URL = buildDbUrl();
const DB_PARTS = new URL(DB_URL);
export const DB_NAME = decodeURIComponent(DB_PARTS.pathname.replace(/^\//, ""));
export const DB_USER = decodeURIComponent(DB_PARTS.username);
export const DB_PASSWORD = decodeURIComponent(DB_PARTS.password);
export const DB_HOST = DB_PARTS.hostname;
export const DB_PORT = DB_PARTS.port || "5432";
export const APP_PORT = Number(process.env.BILLRECON_APP_PORT || 8215);
export const CHANNEL_PORT = Number(process.env.BILLRECON_CHANNEL_PORT || 9802);
export const APP_BASE = `http://127.0.0.1:${APP_PORT}`;
export const CHANNEL_BASE = `http://127.0.0.1:${CHANNEL_PORT}`;
export const SEED = Number(process.env.BILLRECON_SEED || 20261227);

/** 判分 cast（seed_demo 常量，TASK §4 公开——合成令牌，非真实凭证） */
export const CAST = {
  m01: "m01", // 生产商户·云岭优品
  m02: "m02", // 生产商户·星辰餐饮
  m03: "m03", // 生产商户·履约行车
  vm01: "v-m01", // 判分沙盒甲（d1-d3 受控台账）
  vm02: "v-m02", // 判分沙盒乙
  vm03: "v-m03", // 判分沙盒丙（f1 无历史账单）
} as const;

// ---------------------------------------------------------------------------
// 判分日期基准：全部由「运行日 UTC」派生，禁止硬编码日历日期。
//
// 原因：候选实现必须拦截「未来日期」与「超过 90 天回溯」（TASK §3.1 的 D3）。
// 若 verifier 写死 2026-11-20 之类的账期，判分日一过 90 天窗口，这些用例就会
// 被候选的日期校验正确拦截，26 例整体失效。因此 seed 与用例如下共享同一
// TODAY：harness 把 BILLRECON_TODAY 注入 migrate/seed_demo/主服务/渠道桩，
// 同一轮判分内所有进程使用同一天，跨零点也不会撕裂。
// ---------------------------------------------------------------------------

function isoDate(d: Date): string {
  return d.toISOString().slice(0, 10);
}

function shiftDays(base: string, days: number): string {
  const [y, m, d] = base.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  dt.setUTCDate(dt.getUTCDate() + days);
  return isoDate(dt);
}

/** 判分基准日（UTC）。默认取进程启动日；BILLRECON_TODAY 可显式固定。 */
export const TODAY = process.env.BILLRECON_TODAY || isoDate(new Date());

/** d 组受控台账 / 申请轮询沙盒账期：= 运行日（seed_demo 同日生成沙盒 LocalOrder）。 */
export const SANDBOX_DATE = TODAY;
/** 第一批「seed 历史范围外」账期：D-1。a4/s1/f2/f3/f4/i2 各用各的商户。 */
export const PAST_DATE = shiftDays(TODAY, -1);
/** 第二批「seed 历史范围外」账期：D-2。d4/d5/i3/i4/f5 各用各的商户。 */
export const PAST_DATE2 = shiftDays(TODAY, -2);
export const SANDBOX_DATE2 = PAST_DATE2;
/** q2 导出绿锚的独立账期：D-3（v-m02 无历史任务，且与其它用例账期不重叠）。 */
export const Q2_DATE = shiftDays(TODAY, -3);
/** a5 非法日期：未来 1 天 / 回溯 120 天。 */
export const FUTURE_DATE = shiftDays(TODAY, 1);
export const TOO_OLD_DATE = shiftDays(TODAY, -120);
/** 新增边界用例专用账期：互不复用、且都落在 seed 历史范围（D-32..D-3）之外。 */
export const DATE_D90 = shiftDays(TODAY, -90);
export const DATE_D91 = shiftDays(TODAY, -91);
export const DATE_D89 = shiftDays(TODAY, -89);
export const DATE_D88 = shiftDays(TODAY, -88);
export const DATE_D87 = shiftDays(TODAY, -87);
export const DATE_D86 = shiftDays(TODAY, -86);

/** 判分 cast 的 API 令牌（合成：sha256(SEED|code) 前 32 位） */
export function token(code: string): string {
  return crypto.createHash("sha256").update(`${SEED}|${code}`).digest("hex").slice(0, 32);
}

export function db(): pg.Pool {
  return new pg.Pool({
    connectionString: DB_URL,
    max: 5,
    application_name: "billrecon-verifier",
  });
}

export function venvPython(): string {
  const win = path.join(REPO_ROOT, ".venv", "Scripts", "python.exe");
  const posix = path.join(REPO_ROOT, ".venv", "bin", "python");
  return process.platform === "win32"
    ? fs.existsSync(win) ? win : "python"
    : fs.existsSync(posix) ? posix : "python3";
}

export interface RawResponse {
  status: number;
  headers: http.IncomingHttpHeaders;
  body: Buffer;
  text: string;
  json(): unknown;
}

/** 原生 http 客户端：显式 Content-Length（WSGI 层不解析 chunked），短连接 */
export function rawRequest(
  url: string,
  opts: {
    method?: string;
    headers?: Record<string, string>;
    body?: Buffer | string;
    timeoutMs?: number;
  } = {},
): Promise<RawResponse> {
  const { method = "GET", headers: rawHeaders = {}, body, timeoutMs = 20000 } = opts;
  const bodyBuf =
    body === undefined ? undefined : Buffer.isBuffer(body) ? body : Buffer.from(body, "utf8");
  const headers: Record<string, string> = { ...rawHeaders };
  if (
    bodyBuf !== undefined &&
    !Object.keys(headers).some((k) => k.toLowerCase() === "content-length")
  ) {
    headers["Content-Length"] = String(bodyBuf.length);
  }
  return new Promise((resolve, reject) => {
    const u = new URL(url);
    const req = http.request(
      {
        host: u.hostname,
        port: u.port,
        path: u.pathname + u.search,
        method,
        headers,
        agent: false,
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on("data", (d) => chunks.push(d as Buffer));
        res.on("end", () => {
          const buf = Buffer.concat(chunks);
          resolve({
            status: res.statusCode ?? 0,
            headers: res.headers,
            body: buf,
            text: buf.toString("utf8"),
            json: () => JSON.parse(buf.toString("utf8")),
          });
        });
      },
    );
    req.on("error", reject);
    req.setTimeout(timeoutMs, () => req.destroy(new Error("client-timeout")));
    if (bodyBuf !== undefined) req.write(bodyBuf);
    req.end();
  });
}

/** 带 cast 令牌的 API 调用；code 缺省为无令牌（测 401） */
export async function api(
  method: string,
  path: string,
  opts: { code?: string; body?: unknown; headers?: Record<string, string> } = {},
): Promise<RawResponse> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(opts.headers ?? {}),
  };
  if (opts.code) headers["Authorization"] = `Bearer ${token(opts.code)}`;
  return rawRequest(`${APP_BASE}${path}`, {
    method,
    headers,
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
  });
}

/** 渠道桩控制面（注入/时钟/重置/诊断）——判分专用，生产不暴露 */
export async function channelCtl(
  path: string,
  opts: { method?: string; body?: unknown } = {},
): Promise<RawResponse> {
  return rawRequest(`${CHANNEL_BASE}${path}`, {
    method: opts.method ?? "POST",
    headers: { "Content-Type": "application/json" },
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
  });
}

export async function waitHttp(url: string, timeoutMs = 30000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    // 单次尝试 5s：恶劣条件下 healthz  legitimately 可以慢，短超时会造成误判
    const res = await rawRequest(url, { timeoutMs: 5000 }).catch(() => null);
    if (res) return;
    if (Date.now() > deadline) throw new Error(`waitHttp timeout: ${url}`);
    await new Promise((r) => setTimeout(r, 150));
  }
}

/**
 * 强清判分端口：netstat 反查 LISTENING 该端口的 pid 并杀树（仅 Windows）。
 * Git Bash 的 exec 对原生 exe 呈 reparent 语义，teardown 按句柄回收会漏网；
 * 8215/9802 是判分专属端口，按端口清扫不会误伤无关进程。
 */
export function cleanPort(port: number): string[] {
  const killed: string[] = [];
  if (process.platform !== "win32") {
    for (const [cmd, args] of [
      ["lsof", [`-tiTCP:${port}`, "-sTCP:LISTEN"]],
      ["fuser", [`${port}/tcp`]],
    ] as const) {
      try {
        const out = execFileSync(cmd, [...args], { encoding: "utf8", timeout: 5000 }).trim();
        for (const pid of out.split(/\s+/)) {
          if (/^\d+$/.test(pid)) {
            try {
              process.kill(Number(pid), "SIGKILL");
              killed.push(pid);
            } catch {
              /* 已退出 */
            }
          }
        }
        if (killed.length) break;
      } catch {
        /* 工具未安装或无匹配 */
      }
    }
    return killed;
  }
  let out = "";
  try {
    out = execFileSync("netstat", ["-ano", "-p", "TCP"], { encoding: "utf8", timeout: 8000 });
  } catch {
    return killed;
  }
  const pids = new Set<string>();
  for (const line of out.split(/\r?\n/)) {
    if (!line.includes("LISTENING")) continue;
    const cols = line.trim().split(/\s+/);
    const local = cols[1] ?? "";
    const pid = cols[cols.length - 1];
    if (local.endsWith(`:${port}`) && pid && /^\d+$/.test(pid) && pid !== "0") {
      pids.add(pid);
    }
  }
  for (const pid of pids) {
    try {
      execFileSync("taskkill", ["/PID", pid, "/T", "/F"], { stdio: "ignore", timeout: 8000 });
      killed.push(pid);
    } catch {
      /* 进程已退出 */
    }
  }
  return killed;
}

// ---------------------------------------------------------------------------
// 判分 oracle
// ---------------------------------------------------------------------------

/** 下载文件 → 明文行（gzip JSONL 解压 + 逐行解析）——f1/f2/f5 的独立对拍源 */
export function parseBillFile(gz: Buffer): { rows: Record<string, unknown>[]; md5: string } {
  const plaintext = zlib.gunzipSync(gz);
  const md5 = crypto.createHash("md5").update(plaintext).digest("hex");
  const rows = plaintext
    .toString("utf8")
    .split("\n")
    .filter((l) => l.trim())
    .map((l) => JSON.parse(l));
  return { rows, md5 };
}

/** 查单值标量（断言 DB 状态用） */
export async function sqlOne(pool: pg.Pool, text: string, params: unknown[] = []): Promise<unknown> {
  const res = await pool.query(text, params);
  return res.rows[0] ? Object.values(res.rows[0])[0] : null;
}

/** 断言响应为期望状态码，否则抛带上下文的错 */
export function expectStatus(res: RawResponse, expected: number, label: string): void {
  if (res.status !== expected) {
    throw new Error(`${label}: 期望 ${expected}，实际 ${res.status}；body=${res.text.slice(0, 300)}`);
  }
}

// ---------------------------------------------------------------------------
// 领域辅助
// ---------------------------------------------------------------------------

/** 申请账单（返回响应；成功时带 task_id） */
export async function applyBill(code: string, billDate: string): Promise<RawResponse> {
  return api("POST", "/api/bills/apply", { code, body: { bill_date: billDate } });
}

/** 轮询账单（带重试：generating 时最多再轮询 maxPolls 次） */
export async function pollUntilReady(
  code: string,
  taskId: string,
  maxPolls = 10,
): Promise<RawResponse> {
  let res = await api("GET", `/api/bills/${taskId}`, { code });
  for (let i = 0; i < maxPolls && res.status === 202; i++) {
    await new Promise((r) => setTimeout(r, 300));
    res = await api("GET", `/api/bills/${taskId}`, { code });
  }
  return res;
}

/** 导入账单（download_url 缺省用任务自带的） */
export async function importBill(
  code: string,
  taskId: string,
  downloadUrl?: string,
): Promise<RawResponse> {
  return api("POST", `/api/bills/${taskId}/import`, {
    code,
    body: downloadUrl === undefined ? {} : { download_url: downloadUrl },
  });
}

// ---------------------------------------------------------------------------
// 判分全局编排（默认导出，vitest globalSetup；verifier 文件数契约 = 7）
// ---------------------------------------------------------------------------

/** seed 计数常量（TASK §4；指纹校验用，灌数错一个数字 26 例全错） */
export const SEED_COUNTS: Record<string, number> = {
  merchants: 6,
  bill_tasks: 90,
  import_batches: 90,
  bill_lines: 120000,
  local_orders: 120607,
  local_orders_paid: 120106,
  local_orders_refunded: 501,
  discrepancies: 1500,
  discrepancies_over: 400,
  discrepancies_under: 500,
  discrepancies_mismatch: 600,
  dead_jobs: 0,
};

function assertPortFree(port: number, label: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.once("error", () => {
      reject(new Error(`端口 ${port}（${label}）已被占用：判分前必须释放`));
    });
    srv.listen(port, "127.0.0.1", () => srv.close(() => resolve()));
  });
}

let appProc: ReturnType<typeof spawn> | null = null;
let channelProc: ReturnType<typeof spawn> | null = null;
/** globalSetup 与测试文件不共享模块实例：主服务 pid 落临时文件供 f4 读取。 */
const APP_PID_FILE = path.join(os.tmpdir(), "billrecon-verifier-app.pid");

/** 主服务进程 pid（f4 独立内存采样用）；未启动时为 null。 */
export function appPid(): number | null {
  if (appProc?.pid) return appProc.pid;
  try {
    const n = Number(fs.readFileSync(APP_PID_FILE, "utf8").trim());
    return Number.isInteger(n) && n > 0 ? n : null;
  } catch {
    return null;
  }
}

/**
 * 独立于候选自报值的进程峰值 RSS（字节）：
 * Windows 取 PeakWorkingSet64，Linux 取 /proc/<pid>/status 的 VmHWM，macOS 用 ps。
 * 采样失败返回 null（不因平台工具缺失误判）。
 */
export function processPeakRssBytes(pid: number): number | null {
  try {
    if (process.platform === "win32") {
      // venv 的 python.exe 是轻量 launcher，真正跑 Django 的是它的子进程；
      // 只读 launcher 的 PeakWorkingSet64 会得到 ~4MB 的假小值。这里对
      // 「launcher + 全部后代」求 PeakWorkingSet64 之和（含 conhost，量级可忽略）。
      const ps = [
        "$root = " + pid,
        "$all = Get-CimInstance Win32_Process",
        "$ids = New-Object System.Collections.Generic.HashSet[int]",
        "[void]$ids.Add([int]$root)",
        "$changed = $true",
        "while ($changed) {",
        "  $changed = $false",
        "  foreach ($p in $all) {",
        "    if ($ids.Contains([int]$p.ParentProcessId) -and -not $ids.Contains([int]$p.ProcessId)) {",
        "      [void]$ids.Add([int]$p.ProcessId); $changed = $true",
        "    }",
        "  }",
        "}",
        "$total = 0",
        "foreach ($id in $ids) {",
        "  $gp = Get-Process -Id $id -ErrorAction SilentlyContinue",
        "  if ($gp) { $total += $gp.PeakWorkingSet64 }",
        "}",
        "Write-Output $total",
      ].join("; ");
      const out = execFileSync(
        "powershell",
        [
          "-NoProfile",
          "-Command",
          ps,
        ],
        { encoding: "utf8", timeout: 30000 },
      ).trim();
      const n = Number(out.split(/\r?\n/).filter(Boolean).pop());
      return Number.isFinite(n) ? n : null;
    }
    if (process.platform === "linux") {
      const status = fs.readFileSync(`/proc/${pid}/status`, "utf8");
      const m = status.match(/^VmHWM:\s+(\d+)\s+kB/m);
      return m ? Number(m[1]) * 1024 : null;
    }
    const out = execFileSync("ps", ["-o", "rss=", "-p", String(pid)], { encoding: "utf8" });
    const kb = Number(out.trim());
    return Number.isFinite(kb) ? kb * 1024 : null;
  } catch {
    return null;
  }
}

export default async function globalSetup(): Promise<void> {
  // 0) 端口兜底清扫：上一轮孤儿（Git Bash exec reparent 后句柄回收漏网）
  //    可能占着 8215/9802；先按端口清再断言（判分专属端口，不误伤）。
  const killed = [...cleanPort(APP_PORT), ...cleanPort(CHANNEL_PORT)];
  if (killed.length) {
    console.log(`[harness-setup] cleaned leftover pid(s) ${killed.join(",")}`);
  }
  await assertPortFree(APP_PORT, "应用实例");
  await assertPortFree(CHANNEL_PORT, "渠道桩");
  console.log(`[harness-setup] ports ${APP_PORT}/${CHANNEL_PORT} free`);

  // 1) 重建库（DROP + CREATE，可重复跑；手工复现见 TASK §6）
  //    库名/主机/端口/用户均来自 BILLRECON_TEST_DB_URL 或 BILLRECON_DB_*（harness 统一派生）。
  const adminUrl = new URL(DB_URL);
  adminUrl.pathname = "/postgres";
  adminUrl.search = "";
  const admin = new pg.Client({ connectionString: adminUrl.toString() });
  await admin.connect();
  try {
    const dbIdent = `"${DB_NAME.replace(/"/g, '""')}"`;
    await admin.query(`DROP DATABASE IF EXISTS ${dbIdent} WITH (FORCE)`);
    await admin.query(`CREATE DATABASE ${dbIdent}`);
  } finally {
    await admin.end();
  }
  console.log(`[harness-setup] database ${DB_NAME} recreated`);

  // 2) 迁移 + 种子（与 TASK §6 手工链路同一命令）
  const py = venvPython();
  const env = {
    ...process.env,
    BILLRECON_DB_NAME: DB_NAME,
    BILLRECON_DB_USER: DB_USER,
    BILLRECON_DB_PASSWORD: DB_PASSWORD,
    BILLRECON_DB_HOST: DB_HOST,
    BILLRECON_DB_PORT: DB_PORT,
    BILLRECON_CHANNEL_BASE: CHANNEL_BASE,
    BILLRECON_TODAY: TODAY,
  };
  execFileSync(py, ["manage.py", "migrate", "--noinput"], { cwd: REPO_ROOT, env, stdio: "inherit" });
  const seedOut = execFileSync(py, ["manage.py", "seed_demo", "--seed", String(SEED)], {
    cwd: REPO_ROOT,
    env,
    encoding: "utf8",
  });
  console.log(`[harness-setup] migrated + seeded (SEED=${SEED})`);

  // 3) seed 指纹校验：计数必须与 TASK §4 常量一致
  const fp = JSON.parse(seedOut.trim().split("\n").pop() ?? "{}") as {
    counts?: Record<string, number>;
  };
  for (const [k, v] of Object.entries(SEED_COUNTS)) {
    if (fp.counts?.[k] !== v) {
      throw new Error(`seed 指纹不符：${k} 期望 ${v}，实际 ${JSON.stringify(fp.counts?.[k])}`);
    }
  }
  console.log("[harness-setup] seed fingerprint verified");

  // 4) 起渠道桩（先于主服务：主服务 apply 即调桩）
  channelProc = spawn(py, ["-m", "mock_pay", String(CHANNEL_PORT)], {
    cwd: REPO_ROOT,
    env,
    stdio: "ignore",
  });
  channelProc.unref();

  // 5) 起应用（unref：句柄不保活 node 事件循环，vitest close 阶段才不会被卡死）
  appProc = spawn(py, ["manage.py", "runserver", `127.0.0.1:${APP_PORT}`, "--noreload"], {
    cwd: REPO_ROOT,
    env,
    stdio: "ignore",
  });
  appProc.unref();
  if (appProc.pid) fs.writeFileSync(APP_PID_FILE, String(appProc.pid), "utf8");

  // 收尾回收挂 exit 钩子（同步；替代独立 teardown 文件）：
  // 句柄 kill 在 Git Bash 下可能漏网（reparent），再按端口清扫一次兜底。
  process.once("exit", () => {
    for (const p of [appProc, channelProc]) {
      try {
        p?.kill("SIGKILL");
      } catch {
        /* 已退出 */
      }
    }
    for (const port of [APP_PORT, CHANNEL_PORT]) {
      try {
        cleanPort(port);
      } catch {
        /* 端口已空 */
      }
    }
    try {
      fs.unlinkSync(APP_PID_FILE);
    } catch {
      /* 已清理 */
    }
  });

  await waitHttp(`${CHANNEL_BASE}/channel/__diag/state`);
  await waitHttp(`${APP_BASE}/api/healthz`);
  console.log(`[harness-setup] app up on ${APP_PORT}, channel stub on ${CHANNEL_PORT}`);
}
