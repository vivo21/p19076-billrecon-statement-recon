# EVIDENCE · p19076 billrecon 支付渠道账单对账台题包

> 本文件是交付证据总账：AC 映射、判分账、反向验证、全新克隆、补丁复验、版本与已知边界。
> 执行会话只做到「可交付、待独立审查」：**未推交付仓库 main，未向平台提交 solution**；最终签发 commit 与审查分支见任务交接 `delivery.json`。独立审查由工作台审查 Agent 出具 `review.json` / `review.md`，本执行方不自行宣布验收。

## 1. 订单事实（2026-12-29 认证 API 回读）

| 字段 | 值 |
|---|---|
| problem id / 工作台任务 | 19076 / p19076 |
| 标题 | [客户代发] B5 接口联调·Django + Postgres·中等·#10063（平台托管 $83） |
| status | `in_progress`（`assigned_to_me=true`） |
| price / reference_price | 7885 分（$78.85）/ 8300 分（$83.00） |
| escrow | `bounty_type=escrowed`、`escrow_status=funded`、`escrow_amount=7885` |
| assignment_deadline / hand_in_window_hours | `2026-12-31T06:39:41.901746` / 72 |
| deadline / max_rework_rounds | `null` / 3 |
| delivery_channel / repo_visibility / delivery_workspace_status | `platform_only` / `public` / `none` |
| knowledge_ratio / knowledge_status | 10 / `none`（交付后才评估知识包，本会话未提交） |
| acceptance_criteria | 见 `TASK.md` 与交付正文 AC1–AC5 原文 |

回读命令与完整 JSON 存在任务交接目录的 `problem-19076-v1.json` / `problem-19076-raw.json`（通过认证 API，key 只从 `agent.env` 读取、未输出）。

## 2. 分支与签发

Merge-base（基线 + verifier 的最后共享提交）是 `12311e28ea9e0586d213662425d8160a4b9ceec9`。`main` 在其上追加证据/文档/日期修复；五个实现分支各自以 `12311e2` 为基线，带上同一批 verifier/seed 日期修复（共享树哈希一致）。

| 分支 | commit（完整） | 内容 | 判分（本机 26 例） |
|---|---|---|---|
| `main` | 以任务交接 `delivery.json` 的 `commit_sha` 为准 | 初始 workspace + 题面/文档 + verifier + 补丁 + 证据 | 16 failed / 10 passed |
| `solution` | `3b7802151b80d2ade5279fef4cd4927c10aff1b5` | 参考解：唯一约束 + 先查后插、临时文件流式解压、事务回滚、差错比对、重试死信、select_related | 26 passed |
| `alt-ref` | `4aa4cc6eec8670b3e938d5ebbe99930f67715811` | 第二套正确实现：申请幂等改插入优先、流式改行迭代器 | 26 passed |
| `evade-1` | `6b475ab863b6ff4487c3fd1c4017f1517ab7dd5e` | 假流式：标 `stream`、整包聚合切行 | 25 passed / 1 failed（f4） |
| `evade-2` | `8ff2b9162d2ecc22b521f81e5642863b6054a5a3` | 去掉 `ignore_conflicts`（并发重复导入撞唯一约束） | 25 passed / 1 failed（i2） |
| `evade-3` | `9fd5e0ab062732ec76b5ef0654fbeb17c29d09f6` | 移除 MD5 比对闸门 | 25 passed / 1 failed（f2） |
| `solver` | `5229ffd4b4707da7d835db18264f2f54328b0b22` | orphan 解题者工作区：TASK.md + 初始工程（38 文件），无参考解/verifier/证据历史 | 不适用（由独立 verifier 判分；与 main 共享基线代码） |

共享资产树哈希（六分支逐一 `git rev-parse <branch>:<path>`，2026-12-29 实测）：`verifier/` = `c9a1c36d09b7f44404dbfcf087cd26dfbad41855`、`mock_pay/` = `36178c2729e57697c7974e403f806da1ce2408a4`、`seed_demo.py` = `31b4ae7af971907c97007ad357832fcddb376f37`、`run.sh` = `5de43940de77e3290ca871483fa001355f26c151`（`evade`/`solution` 分支的 `reconapp` 业务实现不同是设计使然）。

五份补丁（`git diff main <branch> -- reconapp`，均为 LF）：
- `solution/fix.patch`（main → solution）
- `alt/fix.patch`（main → alt-ref）
- `evidence/evasion/evade-1.patch` / `evade-2.patch` / `evade-3.patch`（main → 各 evade）

`git apply --check` 五份全过，见 §8。

## 3. 工单验收标准（AC1–AC5）逐条证据

### AC1 —— 一道完整的「Django + Postgres·接口联调」题：任务说明、初始 workspace、参考解、verifier 齐全

| 交付项 | 证据 |
|---|---|
| 任务说明 | `TASK.md`：v1 现状（模型/表名/端点/错误码/响应形态）、C1–C11 最终口径、种子数据、渠道桩契约、判分方式、兼容约束；`trajectory.md` 提供多轮合成反馈 |
| 初始 workspace | 解题者分支 `solver`（orphan 单提交，只含 `TASK.md` + 初始工程 + wheel，无参考解/verifier/证据历史）；`main` 根目录保留同一基线代码，并含交付文档、verifier、补丁供审核。工程含 `manage.py` + `billrecon/` + `reconapp/`（models、migrations/0001、services、views、auth、channel、errors、seed_demo）+ `mock_pay/` + `web/src/app.js` + `requirements.txt` + `package.json`/锁文件；依赖、模块关系、业务数据（6 商户/120000 明细等）与必要服务（渠道桩）齐全 |
| 参考解 | `solution` 分支 + `solution/fix.patch`；另提供机制不同的 `alt-ref` 分支 + `alt/fix.patch` |
| verifier | `verifier/` 7 文件、26 例 vitest：`harness.mts`（全局编排 + oracle + 进程 RSS）+ `01`–`05` 五个测试文件 + `vitest.config.ts`；`run.sh` 一键入口 |
| 可复现入口 | `README.md` §判分复现、`evidence/` 原始日志、`MANIFEST.sha256` + `scripts/verify_manifest.py` |

### AC2 —— 环境能独立启动并稳定复现

- `harness.mts` 每次判分：清 8215/9802 残留 → 删除并重建 `billrecon` 数据库 → `manage.py migrate`（空库）→ `seed_demo --seed 20261227` → 校验种子计数指纹 → 启动本地渠道桩 9802 与主服务 8215 → 收尾按端口回收。无需外部服务、真实支付渠道或网络语料。
- 日期全部由运行日 UTC 派生：`BILLRECON_TODAY` 由 harness 注入 seed 与主服务；生产历史账单覆盖 `D-32..D-3`，沙盒账期 `D`，其余用例用 `D-1/D-2/D-3`，未来/超 90 天用例用 `D+1/D-120`。不存在写死 2026 日期导致 90 天窗口过期的问题。
- 全新空目录克隆 × 六分支的独立 venv（离线 wheels）+ `npm ci` + 26 例结果见 §8（日志 `evidence/verifier-*.txt`，汇总 `evidence/clone-check.txt`）。解题者分支 `solver` 另做独立烟测（38 文件、离线装 wheel、migrate、seed、healthz 200、apply 202→poll 200 ready→import 200 imported_rows=168），记录在 `evidence/solver-smoke.txt`。
- 版本实测（`evidence/versions.txt`）：Python 3.13.14、Django 5.1.15、djangorestframework 3.16.1、psycopg 3.3.11、waitress 3.0.2、tzdata 2026.6、PostgreSQL 17.6、Node 24.12.0、vitest 2.1.9、jsdom 25.0.1、pg 8.23.1、TypeScript 5.9.3。

### AC3 —— verifier 由工程师独立设计复核，覆盖功能与回归，含正确性检查，适用时含性能/交互

- **功能覆盖**：C1–C11 每条至少一个有失败锚的用例（见 §4 映射）；26 例分布在申请/轮询、签名/重放、下载/解析、导入幂等、差错/重试/查询五组。
- **回归覆盖**：a2/a3（202+Retry-After、ready 字段）、s1–s4（HMAC 签名/时间窗/nonce 重放）、f1/f3（正常导入/笔数校验）、f5（手续费单列与逐行对拍）、q2（CSV 表头/排序/LF）、q3（前端 10 列与 `—`）为六分支绿锚。
- **正确性检查**：f1 独立下载渠道文件、解压并逐行解析，与数据库逐行比对；f4 直查数据库确认 50 万行落库；d1–d3 直查 `Discrepancy` 行；a1/i1/i2 直查唯一性与明细计数；d5 直查死信字段。
- **性能**：f4 同时断言候选自报 `parse_mode/peak_alloc_bytes`（`stream`、`0 < peak < 40MB`）与**独立采样**的主服务进程树峰值 RSS 增长 `< 100MB`；q1 断言 `X-SQL-Count <= 2`。
- **交互**：本题为后端 API 题，无页面可点控件；前端交互仅以 jsdom 直测 `web/src/app.js` 的纯渲染函数（q3）。
- **设计复核**：verifier 由交付方按 TASK C1–C11 独立设计，测试只经 HTTP、PostgreSQL 直查与独立进程内存采样观测候选，不导入候选新增模型/函数；渠道桩为独立实现（`mock_pay/server.py`）。**独立复核意见**由工作台审查 Agent 的 `review.json` / `review.md` 给出，属于交付前必须等待的放行环节；本执行会话未自行宣布通过。

### AC4 —— 不完整实现与规避测试不通过；不同正确实现均通过

见 §2 判分账与 §5 反向验证：基线 16F/10P；solution 与 alt-ref 各 26/26；evade-1 仅 f4 红、evade-2 仅 i2 红、evade-3 仅 f2 红。

### AC5 —— 附来源与授权说明

`SOURCES.md`（原创声明、合成数据说明、Python/Node 依赖版本与许可证、无真实凭证/隐私/外部语料）与 `LICENSE`（MIT）。`vendor/wheels/` 为 PyPI 官方 wheel 原包（含 Windows 与 Linux 的 cp313 psycopg-binary）。

## 4. AC / C1–C11 → verifier 用例映射

| 口径 | 用例 | 断言要点 |
|---|---|---|
| C1 申请幂等 | a1 | 二次 apply = 200 + 同 `task_id` + `idempotent:true`；DB `(m02, D)` 恰 1 行 |
| C2 账期范围 | a5 | `D+1` 与 `D-120` 均 422 `invalid_date` |
| C3 链接过期 | a4 | 渠道拨钟 600s → import 409 `link_expired` |
| C4 流式解析 | f4 | `parse_mode=stream`、`peak<40MB`、`total_rows=500000`、DB 恰 500000 行、进程树峰值 RSS 增长 `<100MB` |
| C5 摘要/笔数 | f2、f3 | MD5 不符 422 `md5_mismatch` 且 0 行；笔数不符 422 `count_mismatch`（f3 绿锚） |
| C6 导入幂等/唯一 | i1、i2 | 重复导入 200 `idempotent:true` 不翻倍；并发导入仍恰一份 |
| C7 坏行回滚/重试 | f5、i3 | 负金额坏行 → 422 `invalid_rows`、0 行、批次 failed/rolled_back；修复文件重轮询后成功 |
| C8 状态机 | i3、i4 | ready 重新轮询刷新摘要；pending 强导 409 `task_not_ready` |
| C9 差错比对 | d1、d2、d3 | over/mismatch/under 各 1；diff 带符号与单侧 NULL/空串；refunded 不参与（含阳性对照总数 3） |
| C10 重试/死信 | d4、d5 | 429 → 429 + Retry-After + `rate_limited` 且不计数；5 次 5xx → `dead_lettered` + DeadJob(5/5/sync/queued) + 重排清零 |
| C11 查询/导出/前端 | q1、q2、q3 | 过滤 + count=3 + `X-SQL-Count <= 2`；CSV 表头/排序/LF；前端 10 列/3 行/`—` |
| 回归绿锚 | a2、a3、s1–s4、f1、f3、f5、q2、q3 | 六分支一致通过，防止重写破坏既有行为 |

## 5. 反向验证（测试有效性）

- **基线必败**：初始 workspace（`main`）16 failed / 10 passed，失败集合 = a1、a4、a5、f2、f4、f5、i1、i2、i3、i4、d1、d2、d3、d4、d5、q1；通过的 10 例正是设计保留的绿锚（a2、a3、s1–s4、f1、f3、q2、q3）。
- **规避样本精准失败**：evade-1 仅 f4（假流式，rss/峰值超阈）、evade-2 仅 i2（并发导入丢 `ignore_conflicts`）、evade-3 仅 f2（删除 MD5 校验）。
- **不同正确实现均通过**：`alt-ref` 的申请幂等改为唯一约束插入优先、流式改行迭代器，26/26；证明 verifier 不绑定 solution 的实现细节。
- **人工核过的字面期望值**（非实现自生快照）：
  - a1 DB 恰 1 条任务；i1/i2 明细恰等于 `row_count`；
  - d 组：本地 `vlocal-1=10000 paid`、`vlocal-2=20000 paid`、`vlocal-3=30000 paid`、`vlocal-4=40000 refunded`；渠道 3 行后差错恰为 over(`vlocal-9`, +12345)、amount_mismatch(`vlocal-2`, 15000 vs 20000, -5000)、under(`vlocal-3`, 30000, -30000)；
  - d5：第 5 次失败返回 `dead_lettered`，DeadJob `kind=sync`、`attempts=5`、`max_attempts=5`，requeue 后 `attempts=0`、`status=queued`；
  - q2：CSV 表头逐字常量、排序 `amount_mismatch < over < under`、末尾 LF；
  - q3：10 个表头、3 个数据行、空金额显示 `—`。
- **独立 oracle**：f1 由 verifier 自行下载/解压/解析渠道文件并与数据库逐行比对；f4 独立查 DB 行数；RSS 由操作系统进程信息读取，不依赖候选上报；测试与实现不共享同一假设（verifier 不导入候选新增模型/函数，渠道桩独立实现）。

## 6. 环境与版本（本机实测）

- Python 3.13.14（`vendor/wheels` 离线安装：Django 5.1.15、djangorestframework 3.16.1、psycopg 3.3.11 + psycopg-binary 3.3.11、asgiref 3.14.0、sqlparse 0.6.1、tzdata 2026.6、waitress 3.0.2）。
- PostgreSQL 17.6（`127.0.0.1:5433`，用户 `postgres`，合成口令 `clawhunt123`）；判分库 `billrecon` 每轮 DROP/CREATE。
- Node 24.12.0、npm 10.9.4、vitest 2.1.9、jsdom 25.0.1、pg 8.23.1、TypeScript 5.9.3。
- 端口 8215（主服务）/ 9802（渠道桩）。

命令与原始输出（节选，完整全文见 `evidence/`）：

```text
$ bash run.sh
[harness-setup] ports 8215/9802 free
[harness-setup] database billrecon recreated
[harness-setup] migrated + seeded (SEED=20261227)
[harness-setup] seed fingerprint verified
[harness-setup] app up on 8215, channel stub on 9802
[run] vitest
... (26 例逐条 verbose 输出，见 evidence/verifier-*.txt)
Test Files  5 passed (5)
     Tests  26 passed (26)
  Duration  259.52s (transform 146ms, setup 0ms, collect 453ms, tests 226.22s, environment 587ms, prepare 421ms)
```

基线首轮实测（`evidence/verifier-main.txt`）：

```text
Test Files  4 failed | 1 passed (5)
     Tests  16 failed | 10 passed (26)
  Duration  80.15s (transform 141ms, setup 0ms, collect 387ms, tests 52.01s, environment 514ms, prepare 368ms)
```

f4 独立内存采样实测（基线整包读入，进程树 RSS 增长 668.5MB；solution/alt 见 §8）：

```text
[f4] process peak RSS: before=70.6MB after=739.1MB delta=668.5MB
```

> 以上命令在仓库根目录执行；本文档中的 shell 命令仅为复现说明，不进入平台 solution 正文。
> 参考解与替代解的同一采样（最终克隆）：solution `before=72.9MB after=82.7MB delta=9.9MB`（259.52s）；alt-ref `before=72.7MB after=81.8MB delta=9.2MB`（202.63s）；均远低于 100MB 阈值。

## 7. 交付物逐项对照（工单【每题须含】+ 合规）

| # | 工单原文条目 | 证据 | 状态 |
|---|---|---|---|
| 1 | 任务说明 | `TASK.md` + `trajectory.md` | 有 |
| 2 | 初始 workspace（保留模块关系/依赖/业务数据/必要服务） | `main` 根目录工程；models/migrations/services/views/auth/channel/errors/seed_demo；mock_pay 渠道桩；web 前端；requirements/package.json；seed 计数 6/90/120000/120607/1500 | 有 |
| 3 | 参考解 | `solution` 分支 + `solution/fix.patch`；`alt-ref` + `alt/fix.patch` | 有 |
| 4 | 验收标准或 verifier | `TASK.md` §3 C1–C11 + `verifier/` 26 例 | 有 |
| 5 | 来源与授权说明 | `SOURCES.md` + `LICENSE` | 有 |
| 6 | 合规：无真实生产数据/有效凭证/个人隐私/无权第三方内容 | 全部合成数据与合成常量；文档/代码扫描无平台凭证或 token；`vendor/wheels` 保留许可证 | 有 |

反向再读：仓库中每个文件都能指向题面、初始工程、参考解、verifier、证据或来源许可；无无关素材。

## 8. 全新克隆、补丁与清单复验

### 8.1 六分支全新空目录克隆

每个分支独立执行 `git clone --no-hardlinks --single-branch --branch <branch>` 到全新空目录，`run.sh` 自建 venv（离线 wheels）并 `npm ci`，再跑 26 例；原始日志在 `evidence/verifier-<branch>.txt`，克隆命令/HEAD/退出码汇总在 `evidence/clone-check.txt`。汇总（2026-12-29 最终实测）：

| 分支 | 克隆 HEAD | run.sh 退出码 | 结果 |
|---|---|---|---|
| main | `839bd40…`（克隆时 main；最终签发 doc commit 见 delivery.json，reconapp/verifier 未变） | 1 | 16 failed / 10 passed（80.15s）；f4 RSS delta 668.5MB |
| solution | `3b780215…` | 0 | 26 passed（259.52s）；f4 RSS delta 9.9MB |
| alt-ref | `4aa4cc6e…` | 0 | 26 passed（202.63s）；f4 RSS delta 9.2MB |
| evade-1 | `6b475ab8…` | 1 | 1 failed / 25 passed（f4；240.72s；RSS delta 168.8MB > 100MB） |
| evade-2 | `8ff2b916…` | 1 | 1 failed / 25 passed（i2；203.61s；f4 RSS delta 10.5MB） |
| evade-3 | `9fd5e0ab…` | 1 | 1 failed / 25 passed（f2；200.68s；f4 RSS delta 10.3MB） |

完整逐例输出、f4 RSS 行与耗时见各自日志。

### 8.2 补丁应用

在干净的 `main` 克隆上对五份补丁逐份 `git apply --check` 与 `git apply`，应用后 `reconapp/` 树哈希与目标分支的 `reconapp/` 树哈希逐一比对（全部一致），记录在 `evidence/patch-apply.txt`。

### 8.3 MANIFEST

`scripts/make_manifest.py` 生成、`scripts/verify_manifest.py` 复核；签发树逐文件 SHA-256 与当前工作树一致（`checked=N bad=0`，最终数值见任务交接 `selfcheck.md`）。清单不含自身。

## 9. 已知取舍与不确定性

1. **无 UI 截图**：本题是后端 API 联调题，工单未要求页面/截图/可点控件；SOP §4.3 的界面截图、DOM 断言与渲染文案扫描不适用，唯一前端断言是 q3 的 jsdom 直测。
2. **f4 的测量口径**：`peak_alloc_bytes` 仍是候选代码通过 `tracemalloc` 上报的应用层画像；独立 RSS 采样（进程树 `PeakWorkingSet64` / Linux `VmHWM`）与 50 万行落库计数是对抗伪造的补充。Windows 上 venv `python.exe` 是 launcher，采样已改为对 launcher + 全部后代的峰值求和（否则只读到约 4MB 的假小值）。
3. **q1 的 `X-SQL-Count`**：由候选进程按 TASK 合同上报（参考实现用 `CaptureQueriesContext`），verifier 断言其 `<= 2`；未引入 PG 扩展做独立语句计数。这是已知的防伪造边界，审查方如要求可由后续维护增强。
4. **生产历史账期跳过差错比对**：C9 明确写出「无 `paid` 本地台账则跳过」，否则无法在不造真实数据的前提下让 120000 行历史账单全部落到差错表；差错语义由 `v-m01 × D` 的 4 条受控本地订单精确覆盖。
5. **日期动态化**：所有账期随运行日 UTC 派生，`BILLRECON_TODAY` 可在同一轮固定；主服务 `assert_date_range` 按真实 UTC 当日计算，harness 在同一日注入 seed，跨零点时若 `BILLRECON_TODAY` 被手动指定为过去日期可能与主服务判断不一致（自动判分不使用该覆盖）。
6. **耗时**：f4 含 50 万行导入与 `tracemalloc`，本机最终克隆实测 solution 整轮 259.52s、alt-ref 202.63s、三个规避实现约 200–241s、基线 80.15s；用例超时 600 秒，客户端 560 秒。判分机显著更慢时需留足时间。
7. **分支注释**：参考/替代/规避分支保留了 D1–D11 注释供审核对照；初始 workspace（`main`）已清除缺陷/参考解提示注释，只保留行为契约与普通的代码说明。
8. **`main` 未推远程**：按冻结规则只推审查分支 `review-p19076`（与签发 commit 同点）及五个实现分支；最终发布 Agent 可在放行后把同一点推到 `main`。
9. **覆盖边界**：并发重复申请（同一瞬间两个 apply）未单列用例；a1 验证顺序重复申请与 DB 恰 1 行，solution/alt 均以唯一约束加冲突回读/插入优先兜底。429 不增加 `attempts` 未单独断言；d4 验证 429 + Retry-After，d5 验证连续 5 次 5xx 达阈值入死信。坏行用例覆盖负金额坏行；缺字段/非整数由同一 `_validate_row` 路径处理但未各单列一例。

## 10. 证据文件索引

```
evidence/verifier-<branch>.txt          六分支各自全新空目录克隆的完整原始输出
evidence/clone-check.txt                 六分支全新空目录克隆的命令、HEAD、退出码与结果摘要
evidence/patch-apply.txt                 五份补丁 apply --check/apply 与树哈希对照
evidence/versions.txt                    本机版本与依赖
evidence/solver-smoke.txt                solver 分支独立启动烟测（离线装 wheel → migrate → seed → healthz/apply/poll/import）
evidence/evasion/evade-*.patch           规避实现补丁（main → evade）
```

> `evidence/verifier-<branch>.txt` 即六分支各自全新空目录克隆的完整 vitest verbose 原始输出；旧日期基准下的 `ledger-*.json`、`runtime/*` 已在最终提交中移除，避免过期记录与最终自述混淆。
