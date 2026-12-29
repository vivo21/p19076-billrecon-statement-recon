# SELF-CHECK · p19076 billrecon 支付渠道账单对账台题包（执行方自查，仓库内版本）

任务：ClawHunt 问题 19076「[客户代发] B5 接口联调·Django + Postgres·中等·#10063（平台托管 $83）」；工作台任务 p19076；触发事件 63778；
中标 7885 分（$78.85）；平台交付截止 `2026-12-31T06:39:41.901746Z`；`hand_in_window_hours=72`；`max_rework_rounds=3`；`delivery_channel=platform_only`；`repo_visibility=public`；`escrow_status=funded`。
本轮：接管已有 `p19076-billrecon-statement-recon` 现场，完成日期动态化、f4 独立 RSS/落库校验、初始 workspace 注释清理、题面/来源/证据文档、六分支复核与公开仓库准备。结论：**完成自查并冻结；未推交付仓库 main、未向平台提交 solution；等待独立审查与最终发布；无阻塞。**

## 1. §4.1 内容与规格

- **AC1–AC5 映射**：见 `EVIDENCE.md` §3；C1–C11 每条至少一个有失败锚的 verifier 用例（映射表 `EVIDENCE.md` §4）。
- **规格名词**：TASK.md §2/§3 定义了 `bill_date`、`task_id`、`idempotent`、`md5`（解压后明文字节）、`row_count`、`parse_mode=stream`、`peak_alloc_bytes`、`attempts`、`DeadJob`、`over/under/amount_mismatch`、`diff_cents`（渠道−本地，带符号）、`X-SQL-Count`、`CSV 表头`、`link_expired`、`rate_limited`、`dead_lettered` 等全部名词与判定规则；实现与断言逐条对应。
- **边界覆盖**：空/非法/未来/超 90 天日期；重复与并发申请；重复与并发导入；坏行（负金额/缺字段/非整数）整单回滚；50 万行/42MB 大账单；MD5 与笔数不符；过期链接（渠道拨钟 600s）；渠道 429 与连续 5 次 5xx；无本地台账的历史账期（跳过比对）；0/3 条差错；CSV 排序与 LF；10 列前端渲染；权限（缺失令牌/跨商户）在既有 auth 中覆盖。
- **样例合规**：全部数据合成（虚构商户/订单/金额）；无真实个人信息、客户名称、生产数据或有效凭证。`mock_pay` 的 HMAC 密钥、PG 口令、Django SECRET_KEY 默认值均为本机合成常量，并在 `SOURCES.md` 申报。
- **文案语言**：订单原文为中文，题面/文档/注释均为中文；本题无界面文案，唯一前端函数只输出 `—` 作为空金额占位符（这是数据展示，不是界面语言缺失）。

## 2. §4.2 交付物逐项对照

工单【每题须含】：任务说明、初始 workspace（保留模块关系/依赖/业务数据/必要服务）、参考解、验收标准或 verifier；【权利与合规】：来源可追溯、授权覆盖、无真实生产数据/凭证/隐私；【本单技术栈】Django + Postgres；【需求】真实开发场景全栈任务/用户轨迹（接口联调）。

| # | 工单原文条目 | 证据 | 状态 |
|---|---|---|---|
| 1 | 任务说明 | `TASK.md`（v1 现状 + C1–C11 + 种子 + 渠道桩 + 判分）；`trajectory.md` 五轮合成反馈 | 有 |
| 2 | 初始 workspace（保留模块关系/依赖/业务数据/必要服务） | 解题者分支 `solver`（orphan，38 文件，无参考解/verifier/证据历史）与 `main` 根目录同一基线：Django 工程 + 7 模型 + 0001 迁移 + 10 端点 + `seed_demo`（6/90/90/120000/120607/1500/0）+ `mock_pay`（9802）+ `web/src/app.js`；requirements/package 锁文件 | 有 |
| 3 | 参考解 | `solution`（`3b780215…`）+ `solution/fix.patch`；另 `alt-ref`（`4aa4cc6e…`）+ `alt/fix.patch` | 有 |
| 4 | 验收标准或 verifier | `TASK.md` §3 C1–C11 + `verifier/` 26 例（5 测试文件 + harness + 配置） | 有 |
| 5 | 来源与授权说明 | `SOURCES.md`（原创、合成数据、依赖 wheel 版本/许可证、npm 依赖许可证）+ `LICENSE`（MIT） | 有 |
| 6 | 合规（无真实数据/凭证/隐私） | 文档与代码扫描无平台 key/token；全部数据合成；`SOURCES.md` §2 | 有 |
| 7 | 真实项目脱敏或资深工程师构建 | 原创从零 Django 工程与渠道联调场景；无客户既有代码 | 有 |
| 8 | 【竞标请提供】作品/选题/时间/来源 | 交付包内以 `README.md`/`SOURCES.md` 说明；该字段是投标阶段要求，执行阶段不再提交 | 有说明 |

反向再读：仓库每个文件都能指向题面、初始工程、参考解、verifier、证据或来源许可；无无关素材。

## 3. §4.3 证据覆盖

- 后端 API 联调题，工单未点名页面/截图/可点控件；无 UI 截图、DOM 截图或 PNG 哈希证据（不适用）。唯一前端证据是 q3 在 jsdom 中对 `renderDiscrepancies` 的直测（10 列、3 行、空金额 `—`）。
- 每个状态/边界由 26 例程序化覆盖；失败即 vitest exit 1；六分支直连与六分支全新克隆的原始输出入库 `evidence/`。
- 行为主张均由 HTTP 响应 + PostgreSQL 直查 + 独立进程 RSS 采样双侧核对，不依赖单一截图或候选自述。

## 4. §4.4 测试有效性（反向验证）

- **基线实现**：16 failed / 10 passed（失败集 a1,a4,a5,f2,f4,f5,i1,i2,i3,i4,d1,d2,d3,d4,d5,q1）；通过集为设计绿锚 a2,a3,s1–s4,f1,f3,q2,q3。
- **规避样本**：evade-1 仅 f4 红（假流式：整包聚合，自报/独立 RSS 超阈）；evade-2 仅 i2 红（去掉 `ignore_conflicts`，并发重复导入撞唯一约束）；evade-3 仅 f2 红（删除 MD5 校验）。三份补丁均由 `git apply --check` 验证可应用。
- **不同正确实现**：`alt-ref` 26/26（申请幂等改唯一约束插入优先、流式改行迭代器），与 `solution` 机制不同。
- **人工核过的字面期望值**：a1 DB 任务数=1；d 组 `vlocal-1=10000/paid`、`vlocal-2=20000/paid`、`vlocal-3=30000/paid`、`vlocal-4=40000/refunded` 与三条差错的 kind/金额/diff；d5 DeadJob `attempts=5/max_attempts=5/kind=sync` 与 requeue 后 `attempts=0/queued`；q2 表头常量与 `amount_mismatch<over<under`；q3 10 列/3 行/`—`；f4 `total_rows=500000` 与 DB 50 万行。
- **独立 oracle**：f1 自行下载/解压/解析渠道 gzip JSONL 与 DB 逐行比对；f4 直查 DB 行数 + 进程树峰值 RSS；verifier 不导入候选新增模型/函数；渠道桩独立实现（`mock_pay/server.py`）。测试与实现不共享同一错误假设。

## 5. §4.5 真实输入验证

- 50 万行大账单（明文约 42MB、gzip 约 5.3MB）由 `mock_pay` 生成，solution/alt 真正导入并落库 50 万行；基线整包解析实测量级：进程树峰值 RSS 增长 668.5MB（阈值 100MB），solution 见 `evidence/verifier-solution.txt` 的 `[f4]` 行（9.9MB），alt-ref 9.2MB。
- 种子 120000 条历史账单行 + 120607 条本地订单 + 1500 条差错，种子计数指纹由 harness 逐项校验；完整 seed 在每次判分重建。
- 独立 oracle 的守恒核对：f1 渠道文件行数/金额/手续费与 DB 逐行相等；f4 DB 行数 500000；d1–d3 差错行数与字段；d5 死信/重排；i1/i2 明细计数等于 `row_count`。
- 旧 vs 新：基线 16 项联调失败 → 参考解/替代解 26/26；三类规避各自只失败目标用例。

## 6. §4.6 仓库与可访问性

- `git status`：提交后干净；`.gitattributes = * text=auto eol=lf`，tracked 文本为 LF（生成/编辑后已 renormalize）；wheel 为二进制原包。
- 远程：public GitHub 仓库 `vivo21/p19076-billrecon-statement-recon`；按冻结规则只推 `review-p19076`（= 签发 commit）与 `solution`/`alt-ref`/`evade-1..3`，**未推 main**。
- 全新空目录克隆：六个分支独立克隆 + 离线 venv + `npm ci` + 26 例，结果见 `evidence/verifier-*.txt` 与汇总 `evidence/clone-check.txt`；均与直连一致。解题者分支 `solver`（orphan，38 文件，无答案历史）独立烟测 `evidence/solver-smoke.txt`：离线装 wheel rc=0、migrate rc=0、seed rc=0、healthz 200、apply 202→poll 200 ready→import 200（imported_rows=168）。
- 匿名访问：推送后用 `D:/ClawHunt/scripts/linkcheck.py` 与匿名 API/blob/codeload 核对（原始输出在任务交接目录 `linkcheck.txt`/`anon-attachments.txt`/`remote-refs.txt`）。
- 无网盘/登录/提取码；TASK 中 `127.0.0.1` 只用于本地判分服务说明，不是交付附件链接。
- MANIFEST：`scripts/make_manifest.py` 生成、`scripts/verify_manifest.py` 复核 `checked=N bad=0`（最终数值见任务交接 `selfcheck.md`）。

## 7. §4.7 自述一致性

- README/EVIDENCE/SELF-CHECK 的分支数（六）、用例数（26）、结果（基线 10P/16F、solution/alt 26P、evade 各 25P/1F）、版本号（Python 3.13.14 / Django 5.1.15 / DRF 3.16.1 / psycopg 3.3.11 / PostgreSQL 17.6 / Node 24.12.0 / vitest 2.1.9）均与 `evidence/` 原始输出及 `git rev-parse` 回读一致。
- 交付签发 commit 完整 SHA 以任务交接 `delivery.json` 的 `commit_sha` 为准（main 未推；`review-p19076` 指向同一点）。
- 依赖版本来自本机 venv 与 `pip freeze`、`node_modules/*/package.json` 实测。

## 8. §4.8 经济动作

- 交付形态：public GitHub 仓库（代码题包）+ 钉住 commit 的 blob 附件；最终发布由工作台最终发布 Agent 执行 `chlib.submit_solution`（内置 linkcheck）。本执行会话未调用任何改变订单状态的 API、未提交 solution、未发知识包。
- 订单：$78.85（7885 分）、escrow funded、deadline `2026-12-31T06:39:41.901746Z`、max_rework_rounds=3、delivery_channel=platform_only、repo_visibility=public。
- 净收益口径：平台费 25% → 约 $59.14；验收通过后 **96 小时内去管理页「分享订单」** 费率降到 10% → 约 $70.97（放款后无效）。知识包 ratio=10：未分享时约省 $1.97、已分享时约省 $0.79；窗口/内容待放行后由用户拍板，由最终发布 Agent 处理。

## 9. 已知取舍与不确定性

1. 无 UI/截图（后端 API 题；见 §3）。
2. f4 的 `peak_alloc_bytes` 仍是候选上报值；已加独立进程树 RSS 与 50 万行落库校验以对抗伪造。Windows venv python 是 launcher，RSS 采样对 launcher+后代求和（否则只读到约 4MB 假小值）。
3. q1 的 `X-SQL-Count` 由候选进程按合同上报，verifier 断言 `<=2`，未做独立 SQL 计数（需 PG 扩展/日志）；这是明确的防伪造边界。
4. 生产历史账期无本地 `paid` 台账则跳过差错比对（C9 明示）；差错语义由 `v-m01 × D` 受控样本覆盖。
5. 所有日期由运行日 UTC 派生；`BILLRECON_TODAY` 可固定同一轮。跨零点自动判分时主服务按真实 UTC 当日，与 harness 的 `TODAY` 通常一致；手动指定过去日期可能产生 1 天偏差（自动判分不使用覆盖）。
6. f4 耗时较长（本机 solution 整轮约 3.5 分钟；40 万/50 万行导入约 3 分钟），用例超时 600s、客户端 560s；判分机显著更慢时需留足时间。
7. 初始 workspace（`main`）已清除缺陷编号/参考解提示注释；参考/替代/规避分支保留 D1–D11 注释供审核对照。
8. 公开仓库默认分支若由第一个推送的 `review-p19076` 决定，main 待放行后由最终发布 Agent 推送；附件均钉住 commit，不依赖默认分支。
9. 覆盖边界：并发重复申请未单列用例（a1 测顺序幂等与 DB 恰 1 行，实现以唯一约束兜底）；429 不增加 `attempts` 未单独断言（d4 测 429+Retry-After，d5 测 5 次 5xx 入死信）；坏行用例覆盖负金额坏行，缺字段/非整数走同一校验路径。

## 10. 阻塞与未解决问题

- **无执行阻塞**。所有实现、真实测试、六分支克隆与文档均已完成。
- **待工作台独立审查 Agent** 出具 `review.json`/`review.md` 并放行；本执行方不自行宣布验收、未向平台提交 solution（R1）。
