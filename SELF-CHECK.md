# SELF-CHECK · p19076 billrecon 支付渠道账单对账台题包（执行方自查，仓库内版本）

任务：ClawHunt 问题 19076「[客户代发] B5 接口联调·Django + Postgres·中等·#10063（平台托管 $83）」；工作台任务 p19076；触发事件 63778；
中标 7885 分（$78.85）；平台交付截止 `2026-12-31T06:39:41.901746Z`；`hand_in_window_hours=72`；`max_rework_rounds=3`；`delivery_channel=platform_only`；`repo_visibility=public`；`escrow_status=funded`。
本轮：第 1 轮独立审查 fail 的 D1–D7 已按规格修复；verifier 由 26 例扩到 **33 例**；六分支按 33 例重跑并重新生成证据/补丁/清单。结论：**完成自查并冻结；未推交付仓库 main、未向平台提交 solution；等待第 2 轮独立审查与最终发布；无阻塞。**

## 1. §4.1 内容与规格

- **AC1–AC5 映射**：见 `EVIDENCE.md` §3；C1–C11 每条至少一个有失败锚的 verifier 用例（映射表 `EVIDENCE.md` §4）。
- **规格名词**：TASK.md §2/§3 定义了 `bill_date`、`task_id`、`idempotent`、`md5`（解压后明文字节）、`row_count`、`parse_mode=stream`、`peak_alloc_bytes`、`attempts`、`DeadJob`、`over/under/amount_mismatch`、`diff_cents`（渠道−本地，带符号）、`X-SQL-Count`（候选上报，verifier 只断言 ≤2）、CSV 表头、`link_expired`、`rate_limited`、`dead_lettered` 等全部名词与判定规则；实现与断言逐条对应。
- **边界覆盖（与 33 例逐项对应）**：
  - a5/a6：未来 `D+1`、超 90 天 `D-120`、边界 `D-90` 允许、`D-91` 拒绝、空串/非法格式/非字符串日期；
  - a4/a7：渠道拨钟 600s 引起 403→409 映射；伪造本机过期 URL 前置 409 且未下载、0 行；
  - f2/f3/f5/f7：MD5 不符、笔数不符、负金额坏行、float/string/bool/缺 order_no/缺 amount 的 8 类非法行，均 422 + 0 行 + 批次 failed/rolled_back；
  - f4：50 万行/约 42MB 大账单流式 + 独立 RSS + 真实 50 万行落库；
  - f6：md5 空 + row_count NULL 时跳过摘要/笔数校验；
  - i1/i2/i5：顺序重复导入（幂等响应完整字段）、无 paid 台账并发导入、有 paid 台账并发导入（明细与差错都恰一份）；
  - i3/i4：坏行修复后重试、未就绪任务 409；
  - d1–d5：over/under/amount_mismatch 规则与 refunded 排除、429 不计 attempts、5 次 5xx 入死信与重排；
  - q1–q4：列表过滤、CSV 表头/排序/LF/NULL 空串、前端 10 列/空金额 `—`、kind/status 组合过滤；
  - a8：无令牌 401 `unauthenticated`、跨商户 404 `task_not_found`、本人 200。
- **样例合规**：全部数据合成（虚构商户/订单/金额）；无真实个人信息、客户名称、生产数据或有效凭证。`mock_pay` 的 HMAC 密钥、PG 口令、Django SECRET_KEY 默认值均为本机合成常量，并在 `SOURCES.md` 申报。
- **文案语言**：订单原文为中文，题面/文档/注释均为中文；本题无界面文案，唯一前端空值符号为 `—`（数据展示）。

## 2. §4.2 交付物逐项对照

| # | 工单原文条目 | 证据 | 状态 |
|---|---|---|---|
| 1 | 任务说明 | `TASK.md`（v1 现状 + C1–C11 + 种子 + 渠道桩 + 33 例判分）；`trajectory.md` 五轮合成反馈 | 有 |
| 2 | 初始 workspace（保留模块关系/依赖/业务数据/必要服务） | 解题者分支 `solver`（orphan，38 文件，无参考解/verifier/证据历史）与 `main` 根目录同一基线：Django 工程 + 7 模型 + 0001 迁移 + 10 端点 + `seed_demo`（6/90/90/120000/120607/1500/0）+ `mock_pay`（9802）+ `web/src/app.js`；requirements/package 锁文件 | 有 |
| 3 | 参考解 | `solution`（`0b7783b0…`）+ `solution/fix.patch`；另 `alt-ref`（`b472bf38…`）+ `alt/fix.patch`；两者均含 D1–D3 修复 | 有 |
| 4 | 验收标准或 verifier | `TASK.md` §3 C1–C11 + `verifier/` 33 例（5 测试文件 + harness + 配置） | 有 |
| 5 | 来源与授权说明 | `SOURCES.md`（原创、合成数据、依赖 wheel 版本/许可证、npm 依赖许可证）+ `LICENSE`（MIT） | 有 |
| 6 | 合规（无真实数据/凭证/隐私） | 文档与代码扫描无平台 key/token；全部数据合成；`SOURCES.md` §2 | 有 |
| 7 | 真实项目脱敏或资深工程师构建 | 原创从零 Django 工程与渠道联调场景；无客户既有代码 | 有 |
| 8 | 【竞标请提供】作品/选题/时间/来源 | 交付包内以 `README.md`/`SOURCES.md` 说明；该字段是投标阶段要求，执行阶段不再提交 | 有说明 |

反向再读：仓库每个文件都能指向题面、初始工程、参考解、verifier、证据或来源许可；无无关素材。

## 3. §4.3 证据覆盖

- 后端 API 联调题，工单未点名页面/截图/可点控件；无 UI 截图、DOM 截图或 PNG 哈希证据（不适用）。唯一前端证据是 q3 在 jsdom 中对 `renderDiscrepancies` 的直测（10 列、3 行、空金额 `—`）。
- 每个状态/边界由 33 例程序化覆盖（具体列表见 §1）；失败即 vitest exit 1；六分支全新克隆的原始输出入库 `evidence/verifier-*.txt`。
- 行为主张均由 HTTP 响应 + PostgreSQL 直查 + 独立进程 RSS 采样双侧核对，不依赖单一截图或候选自述；q1/q4 的 `X-SQL-Count` 只断言候选上报值 ≤2，TASK 已按此口径写明。

## 4. §4.4 测试有效性（反向验证）

- **基线实现**：**21 failed / 12 passed**（失败集 a1、a4、a5、a6、a7、f2、f4、f5、f7、i1–i5、d1–d5、q1、q4；通过集为设计绿锚 a2、a3、a8、s1–s4、f1、f3、f6、q2、q3）。
- **规避样本**：evade-1 仅 f4 红（假流式：整包聚合，自报/RSS 超阈）；evade-2 仅 i2、i5 红（去掉 BillLine `ignore_conflicts`，两类并发重复导入均撞唯一约束）；evade-3 仅 f2 红（删除 MD5 校验）。三份补丁均由 `git apply --check` 验证可应用。
- **不同正确实现**：`alt-ref` 33/33（申请幂等改唯一约束插入优先、流式改行迭代器），与 `solution` 机制不同；两者均按同一 D1–D3 修复口径通过新增边界。
- **人工核过的字面期望值**：a1 DB 任务数=1；d 组 `vlocal-1=10000/paid`、`vlocal-2=20000/paid`、`vlocal-3=30000/paid`、`vlocal-4=40000/refunded` 与三条差错的 kind/金额/diff；i5 `vlocal-b=55000`、`vlocal-9=12345` 对本地 `vlocal-a=50000`、`vlocal-b=60000` → 明细 2 行、over/mismatch/under 各 1；d4 429 后 attempts=0；d5 DeadJob `attempts=5/max_attempts=5/kind=sync` 与 requeue 后 `attempts=0/queued`；q2 表头常量、`amount_mismatch<over<under`、over.local_amount/under.channel_amount 空串；q3 10 列/3 行/`—`；f4 `total_rows=500000` 与 DB 50 万行；f7 8 类非法行均 422 + 0 行 + 批次 failed/rolled_back。
- **独立 oracle**：f1 自行下载/解压/解析渠道 gzip JSONL 与 DB 逐行比对；f4 直查 DB 行数 + 进程树峰值 RSS；verifier 不导入候选新增模型/函数；渠道桩独立实现（`mock_pay/server.py`）。测试与实现不共享同一错误假设。

## 5. §4.5 真实输入验证

- 50 万行大账单（明文约 42MB、gzip 约 5.3MB）由 `mock_pay` 生成，solution/alt 真正导入并落库 50 万行；基线整包解析实测量级约 668MB 进程树 RSS 增量（阈值 100MB），solution/alt-ref/evade-2/3 约 9–12MB，evade-1 约 169MB。
- 种子 120000 条历史账单行 + 120607 条本地订单 + 1500 条差错，种子计数指纹由 harness 逐项校验；完整 seed 在每次判分重建。
- 独立 oracle 的守恒核对：f1 渠道文件行数/金额/手续费与 DB 逐行相等；f4 DB 行数 500000；d1–d3 差错行数与字段；i5 并发后明细 2 / 差错 3；d4 attempts=0；d5 死信/重排；i1/i2 明细计数等于 `row_count`。
- 旧 vs 新：基线 21 项失败 → 参考解/替代解 33/33；三类规避按设计失败。`evidence/config-override.txt` 另记录非默认库名/端口下的 33 例实跑。

## 6. §4.6 仓库与可访问性

- `git status`：提交后干净；`.gitattributes = * text=auto eol=lf`，tracked 文本为 LF（生成/编辑后已 renormalize）；wheel 为二进制原包。
- 远程：public GitHub 仓库 `vivo21/p19076-billrecon-statement-recon`；按冻结规则只推 `review-p19076`（= 新签发 commit）+ `solution`/`alt-ref`/`evade-1..3`/`solver`，**未推 main**。
- 全新空目录克隆：六个分支独立克隆 + 离线 venv + `npm ci` + 33 例，结果见 `evidence/verifier-*.txt`；均与直连一致。解题者分支 `solver`（orphan，38 文件，无答案历史）独立烟测 `evidence/solver-smoke.txt`：离线装 wheel rc=0、migrate rc=0、seed rc=0、healthz 200、apply 202→poll 200 ready→import 200（imported_rows=168）。
- 匿名访问：推送后用 `D:/ClawHunt/scripts/linkcheck.py` 与匿名 API/codeload 核对（原始输出在任务交接目录 `linkcheck.txt`/`anon-attachments.txt`/`remote-refs.txt`）。
- 无网盘/登录/提取码；TASK 中 `127.0.0.1` 只用于本地判分服务说明，不是交付附件链接。
- MANIFEST：`scripts/make_manifest.py` 生成、`scripts/verify_manifest.py` 复核；最终 `checked=N bad=0`（最终数值见任务交接 `selfcheck.md`）；`evidence/versions.txt` 不再记录旧 commit，`evidence/clone-check.txt` 明确标注 main HEAD 为克隆时点、最终签发 commit 可能仅多文档/证据/manifest 提交。

## 7. §4.7 自述一致性

- README/EVIDENCE/SELF-CHECK 的用例数（33）、结果（基线 21F/12P、solution/alt 33P、evade-1 32P/1F、evade-2 31P/2F、evade-3 32P/1F）、版本号（Python 3.13.14 / Django 5.1.15 / DRF 3.16.1 / psycopg 3.3.11 / PostgreSQL 17.6 / Node 24.12.0 / npm 10.9.4 / vitest 2.1.9）均与 `evidence/` 原始输出及 `git rev-parse` 回读一致。
- 交付签发 commit 完整 SHA 以任务交接 `delivery.json` 的 `commit_sha` 为准（main 未推；`review-p19076` 指向同一点）。
- 依赖版本来自本机 venv 与 `pip freeze`、`node_modules/*/package.json` 实测；`evidence/versions.txt` 已标注最终 SHA 不在其中。

## 8. §4.8 经济动作

- 交付形态：public GitHub 仓库（代码题包）+ 钉住 commit 的 blob 附件；最终发布由工作台最终发布 Agent 执行 `chlib.submit_solution`（内置 linkcheck）。本执行会话未调用任何改变订单状态的 API、未提交 solution、未发知识包。
- 订单：$78.85（7885 分）、escrow funded、deadline `2026-12-31T06:39:41.901746Z`、max_rework_rounds=3、delivery_channel=platform_only、repo_visibility=public。
- 净收益口径：平台费 25% → 约 $59.14；验收通过后 **96 小时内去管理页「分享订单」** 费率降到 10% → 约 $70.97（放款后无效）。知识包 ratio=10：未分享时约省 $1.97、已分享时约省 $0.79；窗口/内容待放行后由用户拍板，由最终发布 Agent 处理。

## 9. 第 1 轮独立审查 D1–D7 处置摘要

- **D1** 严格整数校验：两条参考解 `_validate_row` 拒绝 float/string/bool（含 bool 子类）、缺字段/缺金额；新增 f7（8 类输入）断言 422 + 0 行 + 批次 failed/rolled_back。solution/alt 33/33，基线 f7 失败。
- **D2** 并发差错幂等：两条参考解给 `Discrepancy` 加导入唯一约束（migration 0003）并对所有差错 `bulk_create` 加 `ignore_conflicts=True`；新增 i5（有 paid 台账并发 import）断言明细 2、差错 3（各 1）。solution/alt 通过，基线 i5 失败；evade-2 同时 i2、i5 失败。
- **D3** 幂等 import 响应：两条参考解 `views.py` 幂等分支补 `total_rows/md5/count_ok`；`import_task` 成功路径补 `batch.md5 = md5_actual`；扩展 i1 断言首次与幂等响应完整字段。solution/alt 通过，基线 i1 失败。
- **D4** verifier 扩充 26→33：新增 a6/a7/a8/f6/f7/i5/q4，并扩展 i1/d4/q2；对应 TASK C2/C3/C5/C7/C9/C10/C11/鉴权；六分支重跑结果见 §4/§6。
- **D5** 自述与证据：本文件/EVIDENCE/交付 selfcheck 按 33 例实际覆盖重写；`versions.txt` 删除旧 commit 行；`clone-check.txt` 标注克隆时点与最终签发 commit 的差异；重新生成 MANIFEST 并校验。
- **D6** 配置覆盖：harness 统一派生 `BILLRECON_TEST_DB_URL` / `BILLRECON_DB_*` 并把完整连接参数与 `BILLRECON_CHANNEL_BASE` 注入子进程；mock 下载 URL 用实际监听端口、密钥读环境变量；非默认库名/端口 33 例实跑记录在 `evidence/config-override.txt`。
- **D7** q1 `X-SQL-Count`：按审查要求把口径写实（候选上报，verifier 只断言 ≤2，不独立统计）；TASK §2/C11、README、EVIDENCE、SELF-CHECK 同步。

## 10. 已知取舍与不确定性

1. 无 UI/截图（后端 API 题；见 §3）。
2. f4 的 `peak_alloc_bytes` 仍是候选上报值；已加独立进程树 RSS 与 50 万行落库校验以对抗伪造。Windows venv python 是 launcher，RSS 采样对 launcher+后代求和（否则只读到约 4MB 假小值）；macOS `ps -o rss=` 是当前 RSS，独立采样主要按 Windows/Linux 设计。
3. q1/q4 的 `X-SQL-Count` 只验证数值 `<=2`，未做独立 SQL 计数——TASK/README/EVIDENCE 已统一写明。
4. 生产历史账期无本地 `paid` 台账则跳过差错比对（C9 明示）；差错语义与并发幂等由 `v-m01 × D`、`v-m02 × D` 受控样本覆盖。
5. 所有日期由运行日 UTC 派生；`BILLRECON_TODAY` 可固定同一轮。跨零点自动判分时主服务按真实 UTC 当日，与 harness 的 `TODAY` 通常一致；手动指定过去日期可能产生 1 天偏差（自动判分不使用覆盖）。
6. f4 耗时较长（solution/alt-ref 整轮约 3.5–4.5 分钟），用例超时 600s、客户端 560s；判分机显著更慢时需留足时间。
7. 初始 workspace（`main`）已清除缺陷/参考解提示注释；参考/替代/规避分支保留 D1–D11 注释供审核对照。
8. 公开仓库默认分支为 `review-p19076`；`main` 待放行后由最终发布 Agent 推送同一点。
9. 覆盖边界：并发重复申请未单列用例（a1 测顺序幂等与 DB 恰 1 行，实现以唯一约束兜底）；fee 负数未单列（TASK 只要求 fee 为整数）；`order_no` 非字符串按非法行处理。非默认配置矩阵只做了 solution 分支实跑（`evidence/config-override.txt`）。

## 11. 阻塞与未解决问题

- **无执行阻塞**。所有 D1–D7 修复、33 例重跑、六分支克隆与文档/清单更新已完成。
- **待工作台独立审查 Agent** 出具第 2 轮 `review.json`/`review.md` 并放行；本执行方不自行宣布验收、未向平台提交 solution（R1）。
