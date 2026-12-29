# billrecon 支付渠道账单对账台 · 接口联调任务（Django + PostgreSQL · 中等）

> 形态：既有项目内的接口联调　｜　难度：中等　｜　本题包包含：任务说明（本文件）、初始 workspace（解题者分支 `solver`；交付仓库 `main` 根目录也保留同一份基线代码）、参考解（分支 `solution` 与 `solution/fix.patch`）、另一套正确实现（分支 `alt-ref` 与 `alt/fix.patch`）、规避实现（分支 `evade-1..3` 与 `evidence/evasion/evade-*.patch`）、独立 verifier（`verifier/`）。

## 1. 你的工作区与环境

初始 workspace 是 Django 工程（`manage.py`、`billrecon/`、`reconapp/`、`mock_pay/`、`web/`）。做题时请使用 `solver` 分支：它只含本文件与初始工程，不含参考解、verifier 或它们的提交历史。交付仓库的 `main` 根目录保留同一份基线代码，同时带交付文档、verifier 与参考补丁供审核。请只修改 `reconapp/` 下的业务代码与迁移（确有必要时也可修复 `web/src/app.js`）；`mock_pay/` 与 `seed_demo` 的计数口径不属于可改范围，判分使用客户侧的独立 verifier、独立渠道桩进程与独立副本。

环境：

- Python 3.10+（判分环境 Python 3.13）；依赖见 `requirements.txt`：Django 5.1.15、djangorestframework 3.16.1、psycopg[binary] 3.3.11、waitress 3.0.2、tzdata 2026.6。
- 数据库必须是 PostgreSQL（判分环境 17.6）。连接参数都有默认值，可用环境变量覆盖：`BILLRECON_DB_NAME`（默认 `billrecon`）、`BILLRECON_DB_USER`（默认 `postgres`）、`BILLRECON_DB_PASSWORD`（默认 `clawhunt123`）、`BILLRECON_DB_HOST`（默认 `127.0.0.1`）、`BILLRECON_DB_PORT`（默认 `5433`）；判分 harness 另支持 `BILLRECON_TEST_DB_URL`（完整连接串，设置时优先于上述分项）。harness 会把同一组连接参数注入 migrate/seed/主服务，并据同一组参数重建目标库。默认口令是本机判分用的合成常量，不是真实凭证。
- 渠道桩地址 `BILLRECON_CHANNEL_BASE`（默认 `http://127.0.0.1:9802`）；签名共享密钥 `BILLRECON_CHANNEL_SECRET`（默认 `ch-synthetic-shared-key-20261227`，合成常量）；令牌种子 `BILLRECON_SEED`（默认 `20261227`）。
- 判分基准日 `BILLRECON_TODAY`（`YYYY-MM-DD`，缺省为运行日 UTC）：verifier 会把同一个值写入 `seed_demo` 与主服务进程的环境变量；种子数据的日期与判分用例的账期都由它派生。初始实现的账期范围校验按服务器当前 UTC 日计算，与 harness 的 TODAY 在同一轮判分内处于同一 UTC 日。
- 判分固定使用端口 8215（主服务）与 9802（渠道桩），判分前必须空闲；数据库会被 verifier 删除并重建。
- 在仓库根目录可执行：

```bash
python manage.py migrate
python manage.py seed_demo --seed 20261227
python -m mock_pay 9802
python manage.py runserver 127.0.0.1:8215 --noreload
```

客户侧判分入口为 `bash run.sh`（在带 verifier 与 `package.json` 的交付/判分工作区执行；解题者分支不包含它）。

## 2. 现状（v1，初始 workspace 的行为）

身份：除 `GET /api/healthz` 外，所有 `/api/...` 请求必须带 `Authorization: Bearer <token>`。`token = sha256hex("<SEED>|<merchant_code>")` 的前 32 位小写十六进制（`SEED` 来自 `BILLRECON_SEED`，默认 20261227）。缺失或无效一律 `401 {"code":"unauthenticated"}`。

令牌按商户隔离：一个商户只能看到/操作自己的账单任务、差错与死信，访问他人任务按不存在处理（`404 task_not_found`）。

数据模型（`reconapp/models.py`，表名与列名是判分契约，不得改名）：

| 模型 | 表 | 关键字段 |
|---|---|---|
| `Merchant` | `reconapp_merchant` | `code`（判分定位键，如 `m01`、`v-m01`）、`name`、`channel_merchant_id` |
| `BillTask` | `reconapp_billtask` | `merchant`、`bill_date`、`task_id`（32 位 hex，唯一）、`status`（`pending/generating/ready/imported/failed`）、`channel_task_id`、`download_url`、`url_expires_at`、`md5`、`row_count`、`attempts` |
| `ImportBatch` | `reconapp_importbatch` | `task`、`merchant`、`bill_date`、`status`（`parsing/imported/failed/rolled_back`）、`total_rows`、`imported_rows`、`md5`、`count_ok`、`error`、`parse_mode`、`peak_alloc_bytes`、`total_bytes_read` |
| `BillLine` | `reconapp_billline` | `task`、`batch`、`channel_order_no`、`amount_cents`、`fee_cents`、`row_status` |
| `LocalOrder` | `reconapp_localorder` | `merchant`、`order_date`、`order_no`、`amount_cents`、`status`（`paid/refunded`）；唯一键 `(merchant, order_date, order_no)` |
| `Discrepancy` | `reconapp_discrepancy` | `merchant`、`bill_date`、`kind`（`over/under/amount_mismatch`）、`channel_order_no`、`local_order_no`、`channel_amount_cents`、`local_amount_cents`、`diff_cents`、`status`（`open/resolved`） |
| `DeadJob` | `reconapp_deadjob` | `kind`（`sync/import`）、`task`、`merchant`、`attempts`、`max_attempts`（默认 5）、`last_error`、`status`（`queued/dead`） |

金额一律是「分」为单位的整数（BigInteger），禁止 float；账单/下单日期是 `date`，时间戳是带时区的 `timestamptz`（`USE_TZ=True`，存 UTC）。`Discrepancy` 的两个金额字段在单侧缺失时必须为 `NULL`，订单号缺失侧必须为空字符串 `""`。

已上线端点：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/healthz` | 探活（不鉴权）；`{"status":"ok"}` |
| POST | `/api/bills/apply` | 申请渠道账单，请求体 `{"bill_date":"YYYY-MM-DD"}`；新任务 `202`，幂等命中 `200` |
| GET | `/api/bills/{task_id}` | 轮询/读取任务；生成中 `202`，就绪或已导入 `200` |
| POST | `/api/bills/{task_id}/import` | 下载并导入账单，请求体可选 `{"download_url":"..."}`（缺省用任务当前地址） |
| POST | `/api/bills/{task_id}/sync` | 轮询 + 就绪则导入；携带 429/5xx 重试语义 |
| GET | `/api/discrepancies` | 差错列表，可选 `?bill_date=&kind=&status=`；响应头 `X-SQL-Count` |
| GET | `/api/discrepancies/export.csv` | 差错 CSV 导出，过滤参数同上 |
| GET | `/api/jobs/dead` | 本商户死信列表 |
| POST | `/api/jobs/{id}/requeue` | 死信重排（`attempts` 清零、状态回 `queued`） |
| GET | `/api/__diag/mem` | 最近一次导入的内存画像 |

错误响应统一为 JSON 对象 `{"code":"<code>","detail":"<说明>"}`（允许带额外字段）。已定义的错误码：`unauthenticated`（401）、`task_not_found`/`dead_job_not_found`（404）、`invalid_body`/`invalid_date`/`md5_mismatch`/`count_mismatch`/`invalid_rows`（422）、`task_not_ready`/`link_expired`（409）、`channel_apply_failed`/`download_failed`/`poll_failed`/`dead_lettered`（502）、`rate_limited`（429）。

响应形态：

- `POST /api/bills/apply` 新任务：`202`、`Retry-After: 2`，JSON `{"task_id": "...", "status": "generating", "retry_after": 2}`；幂等命中：`200`，JSON 含同一 `task_id` 与 `"idempotent": true`。
- `GET /api/bills/{task_id}`：生成中/等待中 `202` + `Retry-After: 2` + `{"task_id","status","retry_after":2}`；就绪/已导入 `200`，JSON 含 `task_id`、`status`、`bill_date`、`idempotent`、`download_url`、`expires_at`、`md5`、`row_count`。
- `POST /api/bills/{task_id}/import` 成功：`200`，JSON 含 `task_id`、`status:"imported"`、`batch_id`、`imported_rows`、`total_rows`、`md5`、`count_ok`；幂等命中额外含 `"idempotent": true`。
- `GET /api/discrepancies`：`200`，`{"count": N, "discrepancies": [ { "id","merchant_code","merchant_name","bill_date","kind","channel_order_no","local_order_no","channel_amount_cents","local_amount_cents","diff_cents","status" }, ... ]}`，排序 `bill_date, kind, id` 升序。
- `GET /api/discrepancies/export.csv`：`Content-Type: text/csv; charset=utf-8`，表头固定为 `id,merchant_code,bill_date,kind,channel_order_no,local_order_no,channel_amount_cents,local_amount_cents,diff_cents,status`，按 `bill_date, kind, id` 升序，UTF-8、LF 换行、末尾一个换行；`NULL` 金额输出为空串。
- `GET /api/jobs/dead`：`200`，`{"jobs":[ {"id","kind","task_id","merchant_code","attempts","max_attempts","last_error","status"} ]}`。
- `POST /api/jobs/{id}/requeue`：`200`，`{"id": ..., "status": "queued", "attempts": 0}`。
- `GET /api/__diag/mem`：`200`，`{"last_import": {"batch_id","parse_mode","peak_alloc_bytes","total_bytes_read","total_rows"}}` 或 `{"last_import": null}`。

列表/导出查询的 `X-SQL-Count` 是候选实现按合同上报的诊断头（参考实现用 `CaptureQueriesContext` 计数，参考解为 1 条列表查询）。判分只断言该头的数值 `<=2`，**不独立统计数据库语句数**；实现上仍应真正消除 N+1（例如 `select_related("merchant")`），但不要把该头当作独立核验过的性能证据。

## 3. 接口联调需求（最终口径）

### C1 申请幂等

同一个商户（`merchant`）的同一个账期（`bill_date`）至多对应一个账单任务：

- 首次 `POST /api/bills/apply` 正常创建并申请渠道账单，返回 `202`、`Retry-After: 2`，`status` 为 `generating`。
- 重复申请同一 `(merchant, bill_date)` 必须返回 `200`，`idempotent: true`，`task_id` 与首次相同，**不得**再落一条 `BillTask`，也不得再创建新的渠道账单。
- 数据库层必须有 `(merchant, bill_date)` 唯一约束（通过 Django migration 提供）；并发重复申请也不得产生两行。

### C2 账期范围校验

`bill_date` 必须是 `YYYY-MM-DD` 字符串，且满足：

- 不能是未来日期（按服务器当前 UTC 日）；
- 距今不能超过 90 天（即 `today - bill_date <= 90 天`，含第 90 天）。

违反任一条返回 `422 {"code":"invalid_date",...}`。基线只拦格式错误；`reconapp/services.py` 中的 `assert_date_range` 已给出范围口径但尚未接入申请流程。

### C3 下载链接过期

`import`/`sync` 使用下载链接前，必须校验链接自身的 `expires`（Unix 秒）：本机时钟判断已过期 → `409 {"code":"link_expired"}`，不发起下载。渠道侧返回 `403 {"code":"channel_link_expired"}` 时也必须映射为 `409 link_expired`（渠道时钟与本机时钟可能不同）。其他下载失败 → `502 download_failed`。

### C4 流式解析（大账单内存上限）

渠道账单是 gzip 压缩的 JSONL（每行一个 JSON 对象）。导入 50 万行（明文约 42MB、gzip 约 5.3MB）的大账单时：

- 必须逐块解压、逐行解析，不得把整个解压后明文或全部行对象同时聚合在内存里；
- 成功导入后 `ImportBatch.parse_mode = "stream"`，`peak_alloc_bytes > 0` 且 `< 40 * 1024 * 1024`（40MB），`total_bytes_read` 为解压后明文字节数，`total_rows` 等于实际行数（50 万），`imported_rows` 等于实际落库行数；
- 50 万行必须真实落库为 50 万条 `BillLine`，每行 `channel_order_no` 唯一；
- 服务端进程在导入期间的峰值内存增长也必须保持有界：判分同时采样主服务进程树的峰值 RSS 增长，要求 `< 100MB`（详见 §6）。候选自报的 `peak_alloc_bytes` 与独立 RSS 采样必须同时满足。

### C5 摘要与笔数校验

渠道在轮询响应中给出 `md5`（解压后明文字节的 MD5，32 位小写 hex）与 `row_count`。导入时必须：

- 重新计算解压后明文的 MD5，与任务上的 `md5` 不一致 → `422 {"code":"md5_mismatch"}`，一条明细也不得落库；
- 实际行数与 `row_count` 不一致 → `422 {"code":"count_mismatch"}`（基线已有行为，须保留），一条明细也不得落库。

`task.md5` 为空时跳过 MD5 校验；`task.row_count` 为 `NULL` 时跳过笔数校验。

### C6 导入幂等与唯一约束

- 同一任务重复 `import`：第二次必须返回 `200`、`imported_rows` 与 `row_count` 相同、`idempotent: true`，明细数量不翻倍。
- 两个并发 `import` 同一任务：两边都返回 `200`，明细数量仍恰好一份。
- 数据库层必须有 `(task, channel_order_no)` 唯一约束（通过 Django migration 提供）；冲突写库必须安全处理（例如 `bulk_create(..., ignore_conflicts=True)` 或等价机制），不得因并发重复撞唯一约束而 500。
- 已导入任务再次 `import` 不应重新下载或重新插入明细。

### C7 坏行整单回滚与修复重试

逐行解析时，若出现非法行（缺 `order_no`/`amount_cents`、`amount_cents` 不是整数或为负、`fee_cents` 不是整数），整个导入必须失败。这里的「整数」指 JSON 整数（Python `int` 且非 `bool`）：`100.5`、`"100"`、`true`/`false` 均非法，不得用 `int()` 静默截断或把字符串转成数字；`order_no` 必须是非空字符串；缺 `fee_cents` 才按 0 处理：

- 返回 `422 {"code":"invalid_rows"}`；
- 该任务下 `BillLine` 数量为 `0`（已写入的行必须全部回滚）；
- 计入一条失败批次，`ImportBatch.status` 为 `failed` 或 `rolled_back`。

之后渠道替换/修复文件（重新轮询可刷新 `md5`/`row_count`/`download_url`），再次 `import` 必须能成功。因此 `GET /api/bills/{task_id}` 对 `status=ready` 的任务也必须重新轮询渠道并刷新上述字段（不能因为本地已 `ready` 就提前返回旧摘要）。

### C8 任务状态机

- `import`/`sync` 只能对 `ready` 或 `imported` 的任务执行；对 `pending`/`generating`/`failed` 任务调用 `import` → `409 {"code":"task_not_ready"}`，不得创建明细。
- 任务无下载地址且请求体未提供 `download_url` → `409 task_not_ready`。
- 任务状态/字段流转：申请后 `generating`；轮询到渠道 `ready` 后本地 `ready`；导入成功 `imported`；渠道失败 `failed`。

### C9 差错比对

每次成功导入账单（在同一个数据库事务内）都要把渠道明细与本地台账比对，产出 `Discrepancy`：

- 本地台账取数：`LocalOrder.objects.filter(merchant=merchant, order_date=task.bill_date, status="paid")`；`refunded` 订单**不参与**比对。若该商户该账期没有任何 `paid` 本地订单，则跳过比对（不产生任何差错行；生产商户的历史账期与沙盒数据都是这一形态）。
- 以 `order_no`/`channel_order_no` 对齐：
  - `over`（长款）：渠道有、本地 `paid` 无。`channel_order_no` 为渠道单号，`local_order_no = ""`，`channel_amount_cents = 渠道金额`，`local_amount_cents = NULL`，`diff_cents = +渠道金额`。
  - `under`（短款）：本地 `paid` 有、渠道无。`channel_order_no = ""`，`local_order_no` 为本地单号，`channel_amount_cents = NULL`，`local_amount_cents = 本地金额`，`diff_cents = -本地金额`。
  - `amount_mismatch`：两侧都有但金额不等。`channel_order_no = local_order_no = 单号`，两侧金额都记录，`diff_cents = 渠道金额 - 本地金额`（带符号；可为负）。
  - 金额相等：匹配，不产差错。
- 新产出的差错 `status = "open"`；同一账单重复导入（含两个并发 `import`）不得重复产出：明细与差错都必须恰好一份。参考实现为 `Discrepancy` 增加导入唯一键（商户、账期、kind、两侧订单号）并用 `bulk_create(ignore_conflicts=True)` 收口；其他等价机制也可以。
- 例：本地 paid 为 `vlocal-1=10000`、`vlocal-2=20000`、`vlocal-3=30000`，refunded 为 `vlocal-4=40000`；渠道导入 `vlocal-1=10000`、`vlocal-2=15000`、`vlocal-9=12345`，则差错恰为 `over`（`vlocal-9`, 12345, diff +12345）、`amount_mismatch`（`vlocal-2`, 15000 vs 20000, diff -5000）、`under`（`vlocal-3`, 30000, diff -30000）各 1 条，`vlocal-4` 不出现。

### C10 重试与死信

`POST /api/bills/{task_id}/sync` 轮询渠道时：

- 渠道返回 `429`：本次必须返回 `429`，响应头带 `Retry-After`（取渠道给的秒数），JSON `code = "rate_limited"`；429 不计入死信阈值，也不增加 `attempts`。
- 渠道返回 5xx（如 500）：在 `BillTask.attempts` 上累计失败次数（每次失败的 sync 加 1）；未达上限时返回 `502`、`code = "poll_failed"`，并带一个正数 `Retry-After`（退避可自定，建议指数退避并封顶）；累计达到 5 次时本次返回 `502`、`code = "dead_lettered"`，并创建一条 `DeadJob`：
  - `kind = "sync"`，`task` 指向当前任务，`merchant` 为当前商户，`attempts = 5`，`max_attempts = 5`，`status = "queued"`，`last_error` 非空。
- `GET /api/jobs/dead` 返回本商户的死信（含上述字段）；`POST /api/jobs/{id}/requeue` 把 `attempts` 置 0、`status` 置 `queued`、清空 `last_error`，返回 `200 {"id","status":"queued","attempts":0}`。

### C11 差错查询与导出性能/回归

- `GET /api/discrepancies` 过滤正确（`bill_date`/`kind`/`status` 可组合，组合时须同时生效），返回的 `X-SQL-Count` 数值必须满足：3 条差错记录、按 `bill_date` 过滤时 `<= 2`。基线逐行回查商户（N+1）为 4 条；参考解用 `select_related("merchant")` 一次 JOIN 取全（1 条）。如 §2 所述，判分只验证该数值约束，不独立核验语句数真实性。
- 既有正确行为必须保留（判分绿锚，不能为了改缺陷而重写破坏）：
  - `GET /api/bills/{task_id}`：渠道生成中返回 `202` + `Retry-After: 2`；渠道就绪返回 `200` 且含 `download_url`（含 `/channel/v1/bills/file/`、`expires=`、`token=`）、`expires_at`（ISO 8601）、32 位 `md5`、`row_count > 0`。
  - 渠道签名与重放：申请/轮询请求必须用 HMAC-SHA256 按 §5 规则签名；渠道桩对坏签名、超窗时间戳返回 `401 signature_invalid`，同 `(merchant, nonce)` 重放返回 `409 replay_detected`。
  - 正常导入：逐行落库的 `channel_order_no`、`amount_cents`（分）、`fee_cents`（缺省 0）与渠道文件一致；响应 `imported_rows = row_count`、`count_ok = true`。
  - 差错 CSV 导出格式与排序（见 §2）；前端 `renderDiscrepancies` 渲染 10 列表头、数据行数与空金额显示为 `—`。

## 4. 种子数据（`python manage.py seed_demo --seed 20261227`）

命令先 `TRUNCATE ... RESTART IDENTITY CASCADE` 再确定性重建；`SEED` 缺省 20261227。以下计数是判分 harness 的指纹校验常量，改一个数字都会导致 33 例在全局 setup 阶段即失败：

| 维度 | 数量 |
|---|---|
| 商户 | 6（生产 `m01/m02/m03` + 沙盒 `v-m01/v-m02/v-m03`） |
| 账单任务 / 导入批次 | 各 90（3 个生产商户 × 30 天）；`status=imported` |
| 账单明细 | 120000 |
| 本地订单 | 120607（paid 120106 + refunded 501；含沙盒 7 条） |
| 差错 | 1500（over 400 / under 500 / amount_mismatch 600；其中 300 条 resolved） |
| 死信 | 0 |

日期基准 D = 运行日 UTC（或 `BILLRECON_TODAY`）：生产商户历史账单覆盖 `D-32 .. D-3` 共 30 天；沙盒 LocalOrder 的 `order_date = D`：

- `v-m01`：`vlocal-1=10000 paid`、`vlocal-2=20000 paid`、`vlocal-3=30000 paid`、`vlocal-4=40000 refunded`
- `v-m02`：`vlocal-a=50000 paid`、`vlocal-b=60000 paid`
- `v-m03`：`vlocal-x=70000 paid`

沙盒商户没有历史账单任务，其账单文件由渠道桩的注入控制面按用例生成。

## 5. 渠道桩契约（`mock_pay/`，端口 9802）

- 签名：`string_to_sign = METHOD "\n" PATH "\n" TIMESTAMP "\n" NONCE "\n" sha256hex(body)`，`signature = HMAC_SHA256(CHANNEL_SECRET, string_to_sign)` 的小写 hex。请求头 `X-Channel-Timestamp`（Unix 秒）、`X-Channel-Nonce`（uuid4 hex）、`X-Channel-Signature`。时间戳偏离桩时钟超过 300 秒或签名不符 → `401 signature_invalid`；同 `(merchant, nonce)` 重放 → `409 replay_detected`。
- `POST /channel/v1/bills/apply`：按 `(merchant_code, bill_date)` 幂等，返回 `200 {task_id,status:"ready",idempotent}` 或 `202 {...,status:"generating"}`（`slow_generate` 注入时）。
- `GET /channel/v1/bills/{task_id}`：生成中 `202` + `Retry-After`；就绪 `200` 含 `download_url`、`expires_in=300`、`md5`、`row_count`。
- `GET /channel/v1/bills/file/{task_id}?expires=&token=`：校验 `expires`（过期 `403 channel_link_expired`）与 token；返回 gzip JSONL。文件行字段：`order_no`、`amount_cents`、`fee_cents`、`status`。
- 默认账单行由 `(merchant_code, bill_date)` 的 sha256 确定性派生（20–199 行）；`custom_rows`/`big_file` 注入由调用方完全指定。
- 控制面（联调/判分用）：`POST /channel/__inject`（`mode` ∈ `429|500|bad_md5|count_mismatch|slow_generate|custom_rows|big_file`，可带 `times`、`rows`、`merchant_code`、`bill_date`、`target=poll|download|both`）、`POST /channel/__clock {"offset": 秒}`、`POST /channel/__reset`、`GET /channel/__diag/siglog`、`GET /channel/__diag/state`。
- 下载凭据在 URL 的 `token`/`expires` 中，下载请求不再附加 HMAC 头。主服务侧签名实现见 `reconapp/channel.py`，桩侧同规则校验（见 `mock_pay/server.py`）。

## 6. 判分方式（独立 verifier）

客户侧 verifier（`verifier/`，不在可修改范围）由 5 个测试文件 + 1 个 harness + 1 个 vitest 配置构成，共 **33 个用例**：

1. global setup 清扫 8215/9802 端口 → 删除并重建 `billrecon` 数据库 → `manage.py migrate` → `seed_demo --seed 20261227` → 校验种子计数指纹 → 启动渠道桩 9802 与主服务 8215；
2. 通过真实 HTTP 与 PostgreSQL 直查逐例验证 C1–C11，覆盖正确性、边界、并发、故障注入与内存/查询预算；
3. `f4` 大账单用例同时断言：`parse_mode="stream"`、`peak_alloc_bytes` 在 `(0, 40MB)`、`total_rows=500000`、实际落库 `BillLine` 恰 500000 行，并采样主服务进程树的峰值 RSS 增长 `< 100MB`（防止只伪造上报值或只改计数）；
4. 用例分布：`01-apply-poll.test.mts` 8 例（a1–a8：含 D-90/D-91/空/非法日期、本机过期链接不下载、鉴权与商户隔离）、`02-signature-replay.test.mts` 4 例（s1–s4）、`03-download-parse.test.mts` 7 例（f1–f7：含 md5 空/row_count NULL 跳过、非整数/字符串/布尔/缺字段非法行矩阵）、`04-import-idempotent.test.mts` 5 例（i1–i5：含幂等响应完整字段、有本地 paid 台账的并发重复导入）、`05-discrepancy-retry-query.test.mts` 9 例（d1–d5、q1–q4：含 429 后 attempts=0、CSV NULL 空串、kind/status 组合过滤）。

判分以 verifier 的逐例结果为准：全部 33 例通过才算完整实现；基线（未修改的初始 workspace）存在不满足 C1–C11 的行为，会在对应用例上失败；任何用例失败时 `vitest` 退出码非 0。

## 7. 兼容与交付约束

- 保留既有端点路径、方法、状态码、字段名与 §2 的响应形态；保留全部模型/表名/列名；新增列（如有）必须可空或有默认值。
- 所有 schema 变更必须由 Django migrations 提供：`python manage.py migrate` 在空的 PostgreSQL 数据库上必须一次成功，不得依赖手工 SQL。
- 数据库后端必须是 PostgreSQL。
- 不得修改 `verifier/`、`mock_pay/`、`run.sh`、`package.json`、`package-lock.json` 与 `seed_demo` 的计数口径；判分使用独立副本。
- 所有环境相关值（数据库连接、渠道地址/密钥、种子、基准日）必须来自环境变量，不得写死。
- 既有行为回归：`q2`（CSV 导出格式/排序/LF）、`q3`（前端渲染 10 列与 `—`）、a2/a3（轮询语义）、s1–s4（签名/重放）、f1/f3（导入/笔数）必须保持通过。
- 交付形态：修改后的 `reconapp/`（含必要迁移）与必要说明；判分使用客户侧独立 verifier 副本，参考解与替代解由交付方单独保管。
