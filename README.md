# p19076 · billrecon 支付渠道账单对账台 ·「Django + Postgres · 接口联调」中等题包

> ClawHunt 问题 19076（工作台任务 p19076）交付物。**状态：delivering——第 1 轮独立审查 fail 的 D1–D7 已修复，33 例与六分支克隆复验完成，冻结待第 2 轮独立审查；未推交付仓库 main，未向平台提交 solution。**
> 交付签发 commit 以任务交接文件 `delivery.json` 的 `commit_sha` 为准；公开仓库与审查分支见 `delivery.json`。

## 这是什么

一道面向 AI 编程 Agent 的完整基准题（benchmark task）：「Django + Postgres · 接口联调 · 中等」。客户要求每题含任务说明、初始 workspace、参考解、验收标准或 verifier，并要求环境可独立启动、不完整实现与规避实现不通过、不同正确实现均通过、附来源与授权说明。

- **任务说明**：`TASK.md` —— 在一个既有支付渠道账单对账台 v1 上做接口联调：C1 申请幂等、C2 账期范围校验、C3 下载链接过期、C4 50 万行流式解析与内存上限、C5 MD5/笔数校验、C6 导入幂等与唯一约束、C7 坏行整单回滚与修复重试、C8 任务状态机、C9 差错比对、C10 重试与死信、C11 差错查询 N+1 与导出/前端回归。
- **解题者工作区**：orphan 分支 `solver`（单提交 `11ccd6d07a9dca8643cf63969823a064c48b65a0`）——只含 `TASK.md`、`LICENSE`、`.gitignore`/`.gitattributes` 与初始工程（`billrecon/`、`reconapp/`、`mock_pay/`、`web/`、`requirements.txt`、`vendor/wheels/`，共 38 文件）；**不含**参考解、verifier、证据或它们的提交历史。做题时用它，判分时由客户侧独立 verifier 覆盖。
- **初始 workspace**：仓库根目录（git 分支 `main` 的基线代码）——可运行的 Django 5.1.15 + DRF 3.16.1 + PostgreSQL 17.6 账单对账台 v1：7 个模型、初始迁移、10 个 API 端点、确定性 `seed_demo`（6 商户 / 90 任务 / 120000 明细 / 120607 本地订单 / 1500 差错）、本地渠道桩 `mock_pay`（HMAC 签名、重放保护、故障注入）、演示前端 `web/src/app.js`。
- **参考解**：分支 `solution`（`solution/fix.patch`）—— `(merchant, bill_date)` 与 `(task, channel_order_no)` 两个唯一约束 + 先查后插/冲突回读；下载到临时文件后用 `gzip` 逐块解压、逐行解析并计算明文 MD5；`tracemalloc` 计量峰值；MD5/笔数/坏行统一事务回滚；导入事务内联差错比对；`sync` 按 429/5xx 分类重试与死信；`select_related` 消除 N+1。
- **另一套正确实现**：分支 `alt-ref`（`alt/fix.patch`）—— 申请幂等改为唯一约束插入优先、流式解析改为行迭代器，接口行为与参考解等价，用于证明 verifier 不绑定单一实现。
- **不完整/规避实现**：分支 `evade-1..3`（`evidence/evasion/evade-*.patch`），各自只在参考解上退一步：
  - `evade-1` 假流式：`parse_mode` 标 `stream`，实际整包聚合切行 → f4 恰红；
  - `evade-2` 去掉 `bulk_create` 的 `ignore_conflicts`，并发重复导入撞唯一约束 → i2 恰红；
  - `evade-3` 移除 MD5 比对闸门（误信 HTTPS 传输）→ f2 恰红。
- **独立 verifier**：`verifier/`（7 文件）—— **33 个 vitest 用例** + 全局编排 harness（清端口 → 删除重建目标库 → migrate → seed → 指纹校验 → 起渠道桩 + 主服务 → 收尾回收）。用例分组：a1–a8（申请/轮询/日期边界/本机过期链接/鉴权隔离）、s1–s4（签名/重放）、f1–f7（下载/解析/大账单/非法行矩阵/跳过校验）、i1–i5（导入幂等/状态机/有台账并发导入）、d1–d5 + q1–q4（差错/重试死信/查询导出/前端/组合过滤）。测试只经真实 HTTP、PostgreSQL 直查与进程内存采样观测候选，不导入候选新增的模型类。数据库连接（`BILLRECON_TEST_DB_URL` 优先，否则 `BILLRECON_DB_*`）与端口（`BILLRECON_APP_PORT` / `BILLRECON_CHANNEL_PORT`）可覆盖，harness 会把同一组参数注入 migrate/seed/主服务。
- **来源与授权**：`SOURCES.md`、`LICENSE`（全部原创 + 合成数据；第三方依赖版本与许可证清单在 `SOURCES.md`）。
- **合成用户轨迹**：`trajectory.md`（多轮反馈，最终口径以 `TASK.md` 为准）。

## 判分结果（本机实测，原始输出在 `evidence/`）

| 候选 | 结果（33 例） | 失败用例（设计目标） |
|---|---|---|
| 基线（初始 workspace，`main`） | **21 failed, 12 passed** | a1、a4、a5、a6、a7、f2、f4、f5、f7、i1–i5、d1–d5、q1、q4 |
| `solution`（参考解） | **33 passed** | — |
| `alt-ref`（第二套正确实现） | **33 passed** | — |
| `evade-1`（假流式） | **1 failed, 32 passed** | f4 |
| `evade-2`（并发重复导入无冲突保护） | **2 failed, 31 passed** | i2、i5 |
| `evade-3`（无 MD5 闸门） | **1 failed, 32 passed** | f2 |

- 原始日志：`evidence/verifier-<branch>.txt`（vitest verbose 输出，含 setup 与失败断言）。
- 全新空目录克隆（独立 venv + 离线 wheel + `npm ci`）：`evidence/verifier-<branch>.txt`（完整原始输出）、`evidence/clone-check.txt`（HEAD/退出码/摘要）。
- 补丁应用与分支逐字节对照：`evidence/patch-apply.txt`。
- 版本：`evidence/versions.txt`。

## 判分复现

依赖：Python 3.13（3.10+ 可跑候选；离线 wheel 含 cp313 的 psycopg-binary，其他 Python 版本走在线安装回退）、PostgreSQL 17.6（账号需能建库）、Node 18+（本机 24.12.0）与 npm（或 pnpm）。

默认数据库 `127.0.0.1:5433` / `postgres` / `clawhunt123` / `billrecon`；可分别用 `BILLRECON_DB_HOST/PORT/USER/PASSWORD` 覆盖（harness 侧用 `BILLRECON_TEST_DB_URL`）。应用端口 8215、渠道桩端口 9802（渠道桩生成的下载 URL 以 9802 为准，判分固定使用该端口）；判分前需空闲。

```bash
# 一键（优先 vendor/wheels 离线安装；没有 node_modules 时 npm ci，缺 npm 回退 pnpm）
bash run.sh

# 已有环境
node node_modules/vitest/vitest.mjs run --config verifier/vitest.config.ts --reporter=verbose
```

判分某个分支：`git checkout <branch>` 后执行上述命令；或把 `solution/fix.patch`、`alt/fix.patch`、`evidence/evasion/*.patch` 应用到干净 `main`（`git apply --check` 均可通过）再跑。

手工分步复现：

```bash
python manage.py migrate
python manage.py seed_demo --seed 20261227
python -m mock_pay 9802
python manage.py runserver 127.0.0.1:8215 --noreload
```

## 目录结构

```
TASK.md                  题目原文：v1 现状、模型/端点/错误码契约、C1–C11 最终口径、种子数据、渠道桩契约、判分方式
trajectory.md            合成多轮用户反馈
README.md                本文件
SOURCES.md / LICENSE     来源与授权
EVIDENCE.md              判分账、AC 映射、反向验证、克隆/补丁复验、已知偏差
SELF-CHECK.md            执行方八道闸门自查（仓库内版本）
MANIFEST.sha256          签发树文件哈希（scripts/verify_manifest.py 校验）
run.sh                   一键判分入口
manage.py                Django 入口
billrecon/               Django 工程配置（settings/urls/wsgi）
reconapp/                业务应用：models / migrations / services / views / auth / channel / errors / seed_demo
mock_pay/                本地渠道桩（端口 9802，纯 stdlib）
web/                     演示前端（差错的纯 DOM 渲染函数，q3 直测）
verifier/                客户侧独立 verifier：harness.mts + 5 个测试文件（33 例）+ vitest.config.ts
solution/fix.patch       main → solution（参考解）
alt/fix.patch            main → alt-ref（第二套正确实现）
evidence/                判分原始输出、规避补丁、克隆与补丁复验、版本
scripts/                 证据对拍/基准/状态导出/清单生成与校验
vendor/wheels/           PyPI 官方 wheel 原包（离线安装用，许可证见 SOURCES.md）
```

## 已知取舍与边界

- 本题是**后端 API 联调题**：工单没有点名页面、截图或可点控件，SOP §4.3 的界面截图、DOM 断言、PNG 哈希与渲染文案扫描不适用；唯一前端断言是 q3 对 `renderDiscrepancies` 的 jsdom 直测。
- 判分日期全部由运行日 UTC 派生（`BILLRECON_TODAY` 可固定，verifier 注入 seed 与主服务）：种子历史账单覆盖 `D-32..D-3`，沙盒账期 `D`，其他用例用 `D-1/D-2/D-3`；因此不会因为日历跨过 90 天回溯窗口或“未来日期”而失效。
- f4 的 40MB 是候选通过 `ImportBatch.peak_alloc_bytes` 上报的应用层内存画像；verifier 另采主服务进程树峰值 RSS 增长（Windows `PeakWorkingSet64` / Linux `VmHWM`）并要求 `< 100MB`，同时要求真实落库 50 万行——防止只伪造上报值或只改计数。
- q1/q4 的 `X-SQL-Count` 由候选进程按 TASK 合同上报（参考实现用 `CaptureQueriesContext`）；verifier 只断言该头 `<= 2`，**未做独立语句计数**，TASK §2/§3 C11 已按此明确口径。这是本交付明确记录的防伪造边界。
- 性能用例（f4）耗时较长（本机实测约 3.5–4.5 分钟，含 tracemalloc 全程追踪）；客户端超时 560 秒、用例超时 600 秒，整套 33 例约 4–5 分钟。判分机更慢时需按 TASK 端口/超时约定留足时间。
- 生产商户账期若没有任何 `paid` 本地台账则跳过差错比对（C9 已明示）；这是为了让生产/沙盒两类账期在同一实现下都可测。沙盒账期的差错判定用 `v-m01 × D` 的 4 条受控本地订单精确覆盖 over/under/amount_mismatch/refunded 四种口径。
- 参考解与替代解的注释保留了缺陷编号（D1–D11）用于审核对照；初始 workspace（`main`）已清除这些提示注释，只保留行为契约。
- 共享渠道桩与 verifier 在六个分支逐字节一致（`verifier/`、`mock_pay/`、`run.sh`、`seed_demo` 的共享改动随日期修复一起同步）。
