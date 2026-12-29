# EVIDENCE · p19076 billrecon 支付渠道账单对账台题包

> 本文件是交付证据总账：AC 映射、独立审查第 1 轮 D1–D7 处置、判分账、反向验证、全新克隆、补丁复验、版本与已知边界。
> 执行会话只做到「可交付、待独立审查」：**未推交付仓库 main，未向平台提交 solution**；最终签发 commit 与审查分支见任务交接 `delivery.json`。独立复核由工作台审查 Agent 出具 `review.json` / `review.md`，本执行方不自行宣布验收。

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

## 2. 独立审查第 1 轮 D1–D7 处置（缺陷 → 修改 → 测试证据）

第 1 轮独立审查（`review.json` round 1）结论为 fail，提出 7 项可复现缺陷；执行方全部按规格修复，未修改审查报告。以下为处置记录（原始 review 保存在任务交接 `review.json` / `review.md`）。

| 缺陷 | 修改 | 测试证据（修复后） |
|---|---|---|
| D1 [high] solution/alt-ref 用 `int()` 静默截断非整数金额/手续费，违反 C7；verifier 未覆盖 | 两条参考解的 `reconapp/services.py::_validate_row` 改为严格类型校验：`amount_cents`/`fee_cents` 必须是 JSON 整数（`isinstance(v, int)` 且非 `bool`），拒绝 float/string/bool；`order_no` 必须非空字符串；缺 `fee_cents` 才按 0；坏行抛 ValueError 触发整单事务回滚。 | 新增 `f7`（8 组：float amount/fee、string amount/fee、bool amount/fee、缺 order_no、缺 amount）断言 422 `invalid_rows` + 0 行 + 批次 failed/rolled_back；solution/alt-ref 33/33，基线在 f7 失败；i1/f5 回归通过 |
| D2 [high] 并发重复导入含 paid 台账的账单时 Discrepancy 翻倍，违反 C9 | 两条参考解为 `Discrepancy` 增加 `(merchant, bill_date, kind, channel_order_no, local_order_no)` 唯一约束（`models.py` + `migrations/0003_discrepancy_uniq_bill_order.py`），所有差错 `bulk_create` 改为 `ignore_conflicts=True`；保留导入事务，BillLine 原有唯一约束继续收口明细。 | 新增 `i5`（v-m02 × D 有 paid 台账，两并发 import）断言两响应 200、BillLine=2、Discrepancy 恰 3（over/amount_mismatch/under 各 1）；solution/alt-ref 33/33；基线 i5 失败；evade-2（去掉 BillLine 冲突保护）i2、i5 均失败 |
| D3 [medium] 幂等 import 响应缺 `total_rows`/`md5`/`count_ok` | 两条参考解的 `reconapp/views.py::_import_response` 幂等分支补 `total_rows`、`md5`、`count_ok`（与首次成功同字段 + `idempotent:true`）；`services.import_task` 成功路径补 `batch.md5 = md5_actual`，确保首次与幂等响应都返回真实明文 MD5。 | 扩展 `i1`：首次与第二次响应均断言 `imported_rows/total_rows/md5/count_ok` 与 `idempotent`；solution/alt-ref 通过，基线 i1 失败 |
| D4 [medium] verifier 未覆盖 C1–C11 多个明示分支 | verifier 由 26 例扩到 **33 例**：新增 `a6`（D-90 允许、D-91/空串/非法格式/非字符串 422）、`a7`（伪造本机过期 download_url → 409 link_expired + 未下载 + 0 行）、`a8`（无令牌 401、跨商户 404、本人 200）、`f6`（md5 空 + row_count NULL 跳过校验）、`f7`（非法行类型矩阵）、`i5`（有 paid 台账的并发重复导入）、`q4`（kind/status 组合过滤 + X-SQL-Count<=2）；扩展 `i1`（幂等响应字段）、`d4`（429 后 attempts=0）、`q2`（CSV NULL 金额输出空串）。 | 六分支重跑：基线 **21 failed / 12 passed**；solution/alt-ref **33 passed**；evade-1 仅 f4；evade-2 仅 i2、i5；evade-3 仅 f2（原始输出见 §7 与 `evidence/verifier-*.txt`） |
| D5 [medium] SELF-CHECK/EVIDENCE 覆盖声明不实；versions/clone-check 的 commit 未标注 | 重写本文件、`SELF-CHECK.md` 与任务交接 `selfcheck.md` 的覆盖声明，逐项对应实际 33 例；`evidence/versions.txt` 删除旧 git 行并注明最终 SHA 在 `delivery.json`；`evidence/clone-check.txt` 标注「main HEAD 为克隆时点，最终签发 commit 可能仅多文档/证据/manifest 提交（见 delivery.json）」并在最终分支重跑后重生成。 | 33 例逐项结果、`evidence/verifier-*.txt`、`evidence/clone-check.txt`、`evidence/versions.txt`、最终 `scripts/verify_manifest.py` 结果（见 §7.4） |
| D6 [low] `BILLRECON_DB_*` / `BILLRECON_TEST_DB_URL` 覆盖与 harness/mock 实现不一致 | `harness.mts` 统一由 `BILLRECON_TEST_DB_URL`（优先）或 `BILLRECON_DB_*` 构造 `DB_URL`，解析 `DB_NAME/USER/PASSWORD/HOST/PORT`，admin 用同一连接重建目标库，并把 `BILLRECON_DB_*`、`BILLRECON_CHANNEL_BASE`、`BILLRECON_TODAY` 注入 migrate/seed/主服务/渠道桩；`mock_pay/server.py` 的下载 URL 改用 `self.server.server_address[1]`（实际监听端口），`CHANNEL_SECRET` 读取 `BILLRECON_CHANNEL_SECRET` 环境变量。 | 默认配置 33 例验证通过；另以非默认 `BILLRECON_DB_NAME=billrecon_cfg19076`、`BILLRECON_APP_PORT=8235`、`BILLRECON_CHANNEL_PORT=9832` 运行 33 例：**33 passed，197.09s，f4 RSS delta 10.8MB**，harness 输出 `ports 8235/9832 free`、`database billrecon_cfg19076 recreated`，原始输出见 `evidence/config-override.txt` |
| D7 [low] q1 的 `X-SQL-Count` 是候选自报，verifier 只断言 ≤2 | 未引入额外 PG 统计设施；按审查要求把口径写实：`TASK.md` §2/§3 C11 明确该头由候选按合同上报、判分只断言 `<=2`、不独立核验语句数；README/EVIDENCE/SELF-CHECK 同步删除「独立做正确性校验」的表述。 | TASK/README/EVIDENCE/SELF-CHECK 文本一致；q1/q4 断言数值 `<=2`，不再宣称独立统计 |

### 2.1 分支与签发

Merge-base（基线 + verifier 的最后共享提交）是 `12311e28ea9e0586d213662425d8160a4b9ceec9`。`main` 在其上追加证据/文档/日期修复与第二轮修复；五个实现分支各自包含与 `main` 相同的 verifier/mock/seed/run.sh 共享树。

| 分支 | commit（完整） | 内容 | 判分（本机 33 例） |
|---|---|---|---|
| `main` | 以任务交接 `delivery.json` 的 `commit_sha` 为准 | 初始 workspace + 题面/文档 + 33 例 verifier + 补丁 + 证据 | 21 failed / 12 passed |
| `solution` | `0b7783b090aec74fbbb838b6a0b286a6c4811948` | 参考解：唯一约束 + 先查后插、临时文件流式解压、事务回滚、差错比对 + 差错唯一约束、严格整数校验、重试死信、select_related、幂等响应字段 | 33 passed |
| `alt-ref` | `b472bf38118f4444f9a071c806d256ce3e65fd9f` | 第二套正确实现：申请幂等改插入优先、流式改行迭代器；同源修复 D1/D2/D3 | 33 passed |
| `evade-1` | `8fb5625776203f1f6bd6005808a96d77f1d5c344` | 假流式：标 `stream`、整包聚合切行 | 1 failed / 32 passed（f4） |
| `evade-2` | `8c69c40cbfc570be37629ec979c027575675fb44` | 去掉 BillLine `bulk_create` 的 `ignore_conflicts`（并发重复导入撞唯一约束） | 2 failed / 31 passed（i2、i5） |
| `evade-3` | `49eb858223900d0b2d7cb558c85edfed11ebd6d0` | 移除 MD5 比对闸门（仍计算并写入 batch.md5） | 1 failed / 32 passed（f2） |
| `solver` | `11ccd6d07a9dca8643cf63969823a064c48b65a0` | 解题者工作区：TASK.md + 初始工程（38 文件），无参考解/verifier/证据历史 | 不适用（独立 verifier 判分） |

共享资产树哈希（六分支逐一 `git rev-parse <branch>:<path>`，2026-12-29 实测）：`verifier/` = `87a23b066b4b9ff2eb4f8f3ee73c0025794dc150`、`mock_pay/` = `0ae2082e58a66d7a479012309a5ff303bdc6affb`、`seed_demo.py` = `31b4ae7af971907c97007ad357832fcddb376f37`、`run.sh` = `5de43940de77e3290ca871483fa001355f26c151`（五实现分支与 main 的 `reconapp` 业务实现不同是设计使然）。

五份补丁（`git diff main <branch> -- reconapp`，均为 LF）：
- `solution/fix.patch`（main → solution）
- `alt/fix.patch`（main → alt-ref）
- `evidence/evasion/evade-1.patch` / `evade-2.patch` / `evade-3.patch`（main → 各 evade）

`git apply --check` 五份全过，见 §8。

## 3. 工单验收标准（AC1–AC5）逐条证据

### AC1 —— 一道完整的「Django + Postgres·接口联调」题：任务说明、初始 workspace、参考解、verifier 齐全

| 交付项 | 证据 |
|---|---|
| 任务说明 | `TASK.md`：v1 现状（模型/表名/端点/错误码/响应形态）、C1–C11 最终口径、种子数据、渠道桩契约、33 例判分方式、兼容约束；`trajectory.md` 提供多轮合成反馈 |
| 初始 workspace | 解题者分支 `solver`（orphan 单提交，只含 `TASK.md` + 初始工程 + wheel，无参考解/verifier/证据历史）；`main` 根目录保留同一基线代码，并含交付文档、verifier、补丁供审核。工程含 `manage.py` + `billrecon/` + `reconapp/`（models、migrations/0001、services、views、auth、channel、errors、seed_demo）+ `mock_pay/` + `web/src/app.js` + `requirements.txt` + `package.json`/锁文件；依赖、模块关系、业务数据（6 商户/120000 明细等）与必要服务（渠道桩）齐全 |
| 参考解 | `solution` 分支 + `solution/fix.patch`；另提供机制不同的 `alt-ref` 分支 + `alt/fix.patch`；两者均收口 D1–D3（严格整数、并发差错幂等、幂等响应完整字段） |
| verifier | `verifier/` 7 文件、33 例 vitest：`harness.mts`（全局编排 + oracle + 进程 RSS + 配置派生）+ `01`–`05` 五个测试文件 + `vitest.config.ts`；`run.sh` 一键入口 |
| 可复现入口 | `README.md` §判分复现、`evidence/` 原始日志、`MANIFEST.sha256` + `scripts/verify_manifest.py` |

### AC2 —— 环境能独立启动并稳定复现

- `harness.mts` 每次判分：按 `BILLRECON_TEST_DB_URL` / `BILLRECON_DB_*` 派生连接 → 清端口 → 删除并重建目标库 → `manage.py migrate`（空库）→ `seed_demo --seed 20261227` → 校验种子计数指纹 → 启动本地渠道桩与主服务 → 收尾按端口回收。无需外部服务、真实支付渠道或网络语料。
- 日期全部由运行日 UTC 派生：`BILLRECON_TODAY` 由 harness 注入 seed 与主服务；生产历史账单覆盖 `D-32..D-3`，沙盒账期 `D`，其余用例用 `D-1/D-2/D-3` 及新增的 `D-86..D-91`，未来/超 90 天用例用 `D+1/D-120`。不存在写死 2026 日期导致 90 天窗口过期的问题。
- 全新空目录克隆 × 六分支的独立 venv（离线 wheels）+ `npm ci` + 33 例结果见 §7（日志 `evidence/verifier-*.txt`，汇总 `evidence/clone-check.txt`）。解题者分支 `solver` 另做独立烟测（38 文件、离线装 wheel、migrate、seed、healthz 200、apply 202→poll 200 ready→import 200 imported_rows=168），记录在 `evidence/solver-smoke.txt`。
- 默认配置与非默认库名/端口配置均实跑通过（D6）；版本实测见 `evidence/versions.txt`：Python 3.13.14、Django 5.1.15、djangorestframework 3.16.1、psycopg 3.3.11、waitress 3.0.2、tzdata 2026.6、PostgreSQL 17.6、Node 24.12.0、npm 10.9.4、vitest 2.1.9、jsdom 25.0.1、pg 8.23.1、TypeScript 5.9.3。

### AC3 —— verifier 由工程师独立设计复核，覆盖功能与回归，含正确性检查，适用时含性能/交互

- **功能覆盖**：C1–C11 每条至少一个有失败锚的用例（见 §4 映射）；33 例分布在申请/轮询/鉴权、签名/重放、下载/解析/非法行、导入幂等/并发、差错/重试/查询/导出/前端五组。
- **回归覆盖**：a2/a3/a8（202+Retry-After、ready 字段、鉴权/隔离）、s1–s4（HMAC 签名/时间窗/nonce 重放）、f1/f3/f6（正常导入/笔数校验/空摘要跳过）、f5（坏行回滚）、q2（CSV 表头/排序/LF/NULL 空串）、q3（前端 10 列与 `—`）为绿锚；a6 的 D-90 允许、D-91/非法日期拒绝覆盖 C2 边界。
- **正确性检查**：f1 独立下载渠道文件、解压并逐行解析，与数据库逐行比对；f4 直查数据库确认 50 万行落库；f7 直查 BillLine=0 与批次状态；d1–d4 直查 `Discrepancy`/`BillTask`；i1/i2/i5 直查明细/差错计数与幂等响应字段；i4 直查状态机；a8 查 401/404。
- **性能**：f4 同时断言候选自报 `parse_mode/peak_alloc_bytes`（`stream`、`0 < peak < 40MB`）与**独立采样**的主服务进程树峰值 RSS 增长 `< 100MB`；q1/q4 断言 `X-SQL-Count <= 2`（该头由候选按合同上报，TASK 已明确不独立核验真实性）。
- **交互**：本题为后端 API 题，无页面可点控件；前端交互仅以 jsdom 直测 `web/src/app.js` 的纯渲染函数（q3）。
- **设计复核**：verifier 由交付方按 TASK C1–C11 独立设计，测试只经 HTTP、PostgreSQL 直查与独立进程内存采样观测候选，不导入候选新增模型/函数；渠道桩为独立实现（`mock_pay/server.py`）。**第 1 轮独立审查 fail 的 D1–D7 已按上表修复；第 2 轮独立复核仍由工作台审查 Agent 出具 review，本执行方未自行宣布通过。**

### AC4 —— 不完整实现与规避测试不通过；不同正确实现均通过

见 §2 判分账与 §5 反向验证：基线 21F/12P；solution 与 alt-ref 各 33/33；evade-1 仅 f4 红、evade-2 i2 与 i5 红、evade-3 仅 f2 红。

### AC5 —— 附来源与授权说明

`SOURCES.md`（原创声明、合成数据说明、Python/Node 依赖版本与许可证、无真实凭证/隐私/外部语料）与 `LICENSE`（MIT）。`vendor/wheels/` 为 PyPI 官方 wheel 原包（含 Windows 与 Linux 的 cp313 psycopg-binary）。

## 4. AC / C1–C11 → verifier 用例映射（33 例）

| 口径 | 用例 | 断言要点 |
|---|---|---|
| C1 申请幂等 | a1 | 二次 apply = 200 + 同 `task_id` + `idempotent:true`；DB `(m02, D)` 恰 1 行 |
| C2 账期范围/边界 | a5、a6 | D+1、D-120、D-91、空串、非法格式、非字符串 → 422 `invalid_date`；D-90 → 202 |
| C3 链接过期 | a4、a7 | 渠道拨钟 600s → 409 `link_expired`；伪造本机过期 URL → 409 且未下载、0 行 |
| C4 流式解析 | f4 | `parse_mode=stream`、`peak<40MB`、`total_rows=500000`、DB 恰 500000 行、进程树峰值 RSS 增长 `<100MB` |
| C5 摘要/笔数 | f2、f3、f6 | MD5 不符 422 `md5_mismatch` 且 0 行；笔数不符 422 `count_mismatch`；md5 空 + row_count NULL 时跳过校验并 200 |
| C6 导入幂等/唯一 | i1、i2、i5 | 重复导入 200 `idempotent:true` 且响应含完整字段不翻倍；并发导入（无台账与有 paid 台账两种）明细恰一份、差错恰一份 |
| C7 坏行回滚/重试 | f5、f7、i3 | 负金额/非整数/字符串/布尔/缺字段/缺金额 → 422 `invalid_rows`、0 行、批次 failed/rolled_back；修复文件重轮询后成功 |
| C8 状态机 | i3、i4 | ready 重新轮询刷新摘要；pending 强导 409 `task_not_ready` |
| C9 差错比对/幂等 | d1、d2、d3、i5 | over/mismatch/under 各 1；diff 带符号与单侧 NULL/空串；refunded 不参与（含阳性对照总数 3）；并发重复导入差错仍恰 3 |
| C10 重试/死信 | d4、d5 | 429 → 429 + Retry-After + `rate_limited` 且 attempts 保持 0；5 次 5xx → `dead_lettered` + DeadJob(5/5/sync/queued) + 重排清零 |
| C11 查询/导出/前端 | q1、q2、q3、q4 | 过滤 + count=3 + `X-SQL-Count<=2`；CSV 表头/排序/LF/NULL 空串；前端 10 列/3 行/`—`；kind/status 组合过滤 |
| 回归绿锚/鉴权 | a2、a3、a8、s1–s4、f1、f3、f5、f6、q2、q3 | 六分支一致通过，防止重写破坏既有行为；a8 断言 401/404/200 |

## 5. 反向验证（测试有效性）

- **基线必败**：初始 workspace（`main`）**21 failed / 12 passed**；失败集 a1、a4、a5、a6、a7、f2、f4、f5、f7、i1、i2、i3、i4、i5、d1–d5、q1、q4；通过的 12 例正是设计保留的绿锚（a2、a3、a8、s1–s4、f1、f3、f6、q2、q3）。
- **规避样本按设计失败**：evade-1 仅 f4（假流式，峰值/RSS 超阈）；evade-2 仅 i2、i5（并发重复导入无 BillLine 冲突保护；两例均是并发导入）；evade-3 仅 f2（删除 MD5 校验）。
- **不同正确实现均通过**：`alt-ref` 的申请幂等改为唯一约束插入优先、流式改行迭代器，33/33；证明 verifier 不绑定 solution 的实现细节。
- **人工核过的字面期望值**（非实现自生快照）：
  - a1 DB 恰 1 条任务；i1/i2/i5 明细恰等于 `row_count`（i5 为 2）；i5 差错恰为 over/mismatch/under 各 1（总 3）；
  - d 组：本地 `vlocal-1=10000 paid`、`vlocal-2=20000 paid`、`vlocal-3=30000 paid`、`vlocal-4=40000 refunded`；渠道 3 行后差错恰为 over(`vlocal-9`, +12345)、amount_mismatch(`vlocal-2`, 15000 vs 20000, -5000)、under(`vlocal-3`, 30000, -30000)；
  - d4：429 后 `BillTask.attempts=0`；d5：第 5 次失败返回 `dead_lettered`，DeadJob `kind=sync`、`attempts=5`、`max_attempts=5`，requeue 后 `attempts=0`、`status=queued`；
  - q2：CSV 表头逐字常量、排序 `amount_mismatch < over < under`、末尾 LF、over.local_amount 与 under.channel_amount 输出空串；
  - q3：10 个表头、3 个数据行、空金额显示 `—`；f7：8 类非法行均 422 `invalid_rows` + 0 行 + 批次 failed/rolled_back。
- **独立 oracle**：f1 由 verifier 自行下载/解压/解析渠道文件并与数据库逐行比对；f4 独立查 DB 行数；RSS 由操作系统进程信息读取，不依赖候选上报；测试与实现不共享同一假设（verifier 不导入候选新增模型/函数，渠道桩独立实现）。

## 6. 环境与版本（本机实测）

- Python 3.13.14（`vendor/wheels` 离线安装：Django 5.1.15、djangorestframework 3.16.1、psycopg 3.3.11 + psycopg-binary 3.3.11、asgiref 3.14.0、sqlparse 0.6.1、tzdata 2026.6、waitress 3.0.2）。
- PostgreSQL 17.6（`127.0.0.1:5433`，用户 `postgres`，合成口令 `clawhunt123`）；判分库 `billrecon` 每轮 DROP/CREATE。非默认配置实跑使用独立库名/端口（见 `evidence/config-override.txt`）。
- Node 24.12.0、npm 10.9.4、vitest 2.1.9、jsdom 25.0.1、pg 8.23.1、TypeScript 5.9.3。
- 端口默认 8215（主服务）/ 9802（渠道桩）；`BILLRECON_APP_PORT` / `BILLRECON_CHANNEL_PORT` 可覆盖，mock 下载 URL 使用实际监听端口。

命令与原始输出（节选，完整全文见 `evidence/`）：

```text
$ bash run.sh
[harness-setup] ports 8215/9802 free
[harness-setup] database billrecon recreated
[harness-setup] migrated + seeded (SEED=20261227)
[harness-setup] seed fingerprint verified
[harness-setup] app up on 8215, channel stub on 9802
[run] vitest
... (33 例逐条 verbose 输出，见 evidence/verifier-*.txt)
Test Files  5 passed (5)
     Tests  33 passed (33)
  Duration  （见 evidence/clone-check.txt / verifier-solution.txt）
```

基线实测（`evidence/verifier-main.txt`）：

```text
Test Files  4 failed | 1 passed (5)
     Tests  21 failed | 12 passed (33)
```

> 以上命令在仓库根目录执行；本文档中的 shell 命令仅为复现说明，不进入平台 solution 正文。

## 7. 判分结果与全新克隆、补丁复验

### 7.1 判分账（33 例）

| 候选 | 结果 | 失败用例（设计目标） |
|---|---|---|
| 基线（初始 workspace，main/review-p19076 克隆时点） | **21 failed / 12 passed** | a1、a4、a5、a6、a7、f2、f4、f5、f7、i1–i5、d1–d5、q1、q4 |
| `solution` | **33 passed** | — |
| `alt-ref` | **33 passed** | — |
| `evade-1` | **1 failed / 32 passed** | f4 |
| `evade-2` | **2 failed / 31 passed** | i2、i5 |
| `evade-3` | **1 failed / 32 passed** | f2 |

完整原始输出与逐例耗时、f4 RSS 行见 `evidence/verifier-<branch>.txt` 与 `evidence/clone-check.txt`。

最终全新克隆实测（2026-12-29）：main 78.98s / f4 RSS 增量 668.3MB；solution 194.14s / 10.0MB；alt-ref 210.35s / 9.3MB；evade-1 209.57s / 169.0MB；evade-2 214.48s / 10.3MB；evade-3 209.74s / 10.3MB。RSS 为 f4 进程树峰值增量（阈值 100MB）。

### 7.2 六分支全新空目录克隆

每个分支独立执行 `git clone --no-hardlinks --single-branch --branch <branch>` 到全新空目录，`run.sh` 自建 venv（离线 wheels）并 `npm ci`，再跑 33 例；原始日志在 `evidence/verifier-<branch>.txt`，克隆命令/HEAD/退出码汇总在 `evidence/clone-check.txt`。克隆时点 main HEAD 与最终签发 commit 可能仅差文档/证据/manifest 提交（已在 clone-check.txt 标注；最终 SHA 见 delivery.json）。

### 7.3 补丁应用

在干净的 `main` 克隆上对五份补丁逐份 `git apply --check` 与 `git apply`，应用后 `reconapp/` 树哈希与目标分支的 `reconapp/` 树哈希逐一比对（全部一致），记录在 `evidence/patch-apply.txt`。

### 7.4 MANIFEST

`scripts/make_manifest.py` 生成、`scripts/verify_manifest.py` 复核；签发树逐文件 SHA-256 与当前工作树一致（`checked=76 bad=0`；清单含 76 个条目，不含自身）。清单不含自身。

## 8. 交付物逐项对照（工单【每题须含】+ 合规）

| # | 工单原文条目 | 证据 | 状态 |
|---|---|---|---|
| 1 | 任务说明 | `TASK.md` + `trajectory.md` | 有 |
| 2 | 初始 workspace（保留模块关系/依赖/业务数据/必要服务） | 解题者分支 `solver`（orphan，38 文件，无参考解/verifier/证据历史）与 `main` 根目录同一基线：Django 工程 + 7 模型 + 0001 迁移 + 10 端点 + `seed_demo`（6/90/90/120000/120607/1500/0）+ `mock_pay`（9802）+ `web/src/app.js`；requirements/package 锁文件 | 有 |
| 3 | 参考解 | `solution` 分支 + `solution/fix.patch`；`alt-ref` + `alt/fix.patch`；均含 D1–D3 修复 | 有 |
| 4 | 验收标准或 verifier | `TASK.md` §3 C1–C11 + `verifier/` 33 例 | 有 |
| 5 | 来源与授权说明 | `SOURCES.md` + `LICENSE` | 有 |
| 6 | 合规：无真实生产数据/有效凭证/个人隐私/无权第三方内容 | 全部合成数据与合成常量；文档/代码扫描无平台凭证或 token；`vendor/wheels` 保留许可证 | 有 |

反向再读：仓库中每个文件都能指向题面、初始工程、参考解、verifier、证据或来源许可；无无关素材。

## 9. 已知取舍与不确定性

1. **无 UI 截图**：本题是后端 API 联调题，工单未要求页面/截图/可点控件；SOP §4.3 的界面截图、DOM 断言与渲染文案扫描不适用，唯一前端断言是 q3 的 jsdom 直测。
2. **f4 的测量口径**：`peak_alloc_bytes` 仍是候选代码通过 `tracemalloc` 上报的应用层画像；独立 RSS 采样（进程树 `PeakWorkingSet64` / Linux `VmHWM`）与 50 万行落库计数是对抗伪造的补充。Windows 上 venv `python.exe` 是 launcher，采样已改为对 launcher + 全部后代的峰值求和（否则只读到约 4MB 的假小值）。
3. **q1/q4 的 `X-SQL-Count`**：由候选进程按 TASK 合同上报（参考实现用 `CaptureQueriesContext`），verifier 只断言数值 `<= 2`，未引入 PG 扩展做独立语句计数；TASK §2/C11/README/EVIDENCE 已统一按此口径，不再宣称独立正确性校验。这是明确的防伪造边界。
4. **生产历史账期跳过差错比对**：C9 明确写出「无 `paid` 本地台账则跳过」，否则无法在不造真实数据的前提下让 120000 行历史账单全部落到差错表；差错语义与并发幂等由 `v-m01 × D`、`v-m02 × D` 的受控本地订单精确覆盖（d1–d3、i5）。
5. **日期动态化**：所有判分账期随运行日 UTC 派生，`BILLRECON_TODAY` 可在同一轮固定；主服务 `assert_date_range` 按真实 UTC 当日计算，harness 在同一日注入 seed，跨零点时若 `BILLRECON_TODAY` 被手动指定为过去日期可能与主服务判断不一致（自动判分不使用该覆盖）。
6. **耗时**：f4 含 50 万行导入与 `tracemalloc`，本机 solution/alt-ref 整轮约 3.5–4.5 分钟；用例超时 600 秒，客户端 560 秒。判分机显著更慢时需留足时间。
7. **分支注释**：参考/替代/规避分支保留 D1–D11 注释供审核对照；初始 workspace（`main`）已清除缺陷/参考解提示注释，只保留行为契约与普通的代码说明。
8. **`main` 未推远程**：按冻结规则只推审查分支 `review-p19076`（与签发 commit 同点）及五个实现分支/`solver`；最终发布 Agent 可在放行后把同一点推到 `main`。
9. **覆盖边界**：并发重复申请未单列用例（a1 测顺序幂等与 DB 恰 1 行，solution/alt 以唯一约束兜底）；坏行矩阵覆盖 negative（f5）与 float/string/bool/缺字段/缺金额（f7），fee 负数未单列；TASK 只要求 fee 为整数，未规定负数 fee 行为。`order_no` 非字符串按非法行处理（参考实现）。
10. **D6 覆盖路径**：非默认库名/端口只做了 solution 分支实跑（`evidence/config-override.txt`），未对六分支逐一重复该矩阵；默认配置下六分支均已重跑。

## 10. 证据文件索引

```
evidence/verifier-<branch>.txt          六分支各自全新空目录克隆的完整原始输出（33 例）
evidence/clone-check.txt                 六分支全新空目录克隆的命令、HEAD、退出码与结果摘要
evidence/patch-apply.txt                 五份补丁 apply --check/apply 与树哈希对照
evidence/versions.txt                    本机版本与依赖（不含 commit SHA；最终 SHA 见 delivery.json）
evidence/config-override.txt             非默认库名/端口的 33 例实跑原始输出（D6）
evidence/solver-smoke.txt                solver 分支独立启动烟测（离线装 wheel → migrate → seed → healthz/apply/poll/import）
evidence/evasion/evade-*.patch           规避实现补丁（main → evade）
```
