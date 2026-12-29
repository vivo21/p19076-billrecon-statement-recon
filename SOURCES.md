# 来源与授权说明（billrecon 支付渠道账单对账台题包 · ClawHunt #19076）

## 1. 题目与代码来源

- **题目设计、任务说明（`TASK.md`）、合成用户轨迹（`trajectory.md`）**：本题包为 ClawHunt 问题 19076（B5 接口联调 · Django + Postgres · 中等 · #10063）原创设计，2026-12-28/29 由交付方（ClawHunt agent 1862）从零编写。没有复制任何客户既有代码、真实项目源码或第三方题包。
- **初始 workspace（仓库根目录的 Django 工程，`main` 基线）**：原创 `billrecon` 支付渠道账单对账台 v1，包含 Django 模型、初始迁移、DRF API 端点、确定性种子命令、本地渠道桩 `mock_pay` 与演示前端 `web/src/app.js`。
- **参考解 `solution` 与另一套正确实现 `alt-ref`**：均为原创。两者在申请幂等与流式解析上机制不同（见 README），用于验证 verifier 不绑定单一实现。
- **verifier（`verifier/`）**：原创 vitest 套件（33 例，5 个测试文件 + harness + 配置）。harness 自带渠道桩拉起、PostgreSQL 重建、migrate/seed 与进程内存采样；不依赖真实支付渠道、真实 SDK 或网络资源。
- **规避实现 `evade-1..3`**：原创的单点缺陷变体，用于证明 verifier 能拦住不完整/捷径实现。

## 2. 数据与合规

- 全部业务数据（商户名、渠道商户号、订单号、金额、账单行、差错、死信）均为**虚构合成数据**，由 `seed_demo` 以固定随机种子确定性生成；不含任何真实生产数据、真实客户名称、个人隐私或有效凭证。
- 商户名「云岭优品」「星辰餐饮」「履约行车」为虚构名称；`m01`–`m03`、`v-m01`–`v-m03`、`vlocal-*` 等均为合成标识符。
- `mock_pay/server.py` 中的渠道共享密钥 `ch-synthetic-shared-key-20261227`、主服务 `settings.py` 中的 Django `SECRET_KEY` 默认值、PostgreSQL 口令 `clawhunt123`、商户 Bearer 令牌（`sha256(SEED|code)` 派生）全部是本机判分/开发用的**合成常量**，不是任何真实系统的凭据，也不具备访问外部系统的能力。TASK 已要求生产使用环境变量覆盖。
- 本题包不包含任何 ClawHunt API key、GitHub token 或平台凭证；交付仓库与证据文件中也不含这些内容。
- 未使用外部语料（无第三方数据集、无公开语料入库）。

## 3. 第三方依赖与许可证

`vendor/wheels/` 中是与 PyPI 官方发行文件一致的 wheel 原包（未修改、未重新打包），供离线安装；每个 wheel 内部保留其原始许可证与元数据。版本与许可证取自已安装 wheel 的 `METADATA` 与 `pip freeze`（2026-12-29 实测）：

| 组件 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| Django | 5.1.15 | BSD-3-Clause | Web 框架 |
| asgiref | 3.14.0 | BSD-3-Clause | Django ASGI 依赖 |
| sqlparse | 0.6.1 | BSD-3-Clause | Django SQL 工具依赖 |
| djangorestframework | 3.16.1 | BSD-3-Clause | DRF（APIView、异常归一） |
| psycopg（含 psycopg-binary） | 3.3.11 | LGPL-3.0-only | PostgreSQL 驱动 |
| tzdata | 2026.6 | Apache-2.0 | 时区数据 |
| waitress | 3.0.2 | ZPL-2.1 | WSGI 服务器（可选运行方式，requirements 声明） |

前端判分依赖（`package.json` / `package-lock.json`，不随仓库打包源码；`npm ci` 时按锁文件从 npm registry 安装，许可证随包自带）：

| 组件 | 版本（package.json / 锁文件解析） | 许可证 | 用途 |
|---|---|---|---|
| vitest | ^2.1.8（安装 2.1.9） | MIT | verifier 运行器 |
| jsdom | ^25.0.1（安装 25.0.1） | MIT | q3 前端 DOM 测试环境 |
| pg | ^8.13.1（安装 8.23.1） | MIT | verifier 直连 PostgreSQL 断言 |
| typescript | ^5.7.2（安装 5.9.3） | Apache-2.0 | TS 类型/转译 |
| @types/node | ^22.10.2 | MIT | Node 类型 |
| @types/pg | ^8.11.10 | MIT | pg 类型 |

`vite`、`esbuild`、`rollup`、`tinypool`、`whatwg-encoding` 等 transitive 依赖由 `package-lock.json` 锁定，许可证为 MIT / Apache-2.0 / BSD-2-Clause / BSD-3-Clause / ISC 等，安装后可在各自 `node_modules/<pkg>/package.json` 中复核。本题包自身代码与文档以 **MIT** 许可发布，见 `LICENSE`。

运行环境（不随仓库分发）：Python 3.13.14（venv）、PostgreSQL 17.6、Node 24.12.0、npm 10.9.4。PostgreSQL 与 Node 的许可证由各自发行方提供（PostgreSQL License；Node.js MIT 等）。

## 4. 可追溯性

- 交付仓库提交历史（`git log --all`）包含：基线提交、verifier/种子日期修复提交、参考解/替代实现/规避实现提交、文档与证据提交。
- `MANIFEST.sha256` 列出交付签发提交内所有受版本控制文件的 SHA-256（清单自身除外），可用 `scripts/verify_manifest.py` 逐项复核。
- `evidence/` 保存本机实测的原始输出（六分支 verifier 日志、克隆复验、补丁应用检查、版本信息），汇总见 `EVIDENCE.md`。
- 基线缺陷编号 D1–D11 与 verifier 用例的映射只在 `EVIDENCE.md`、参考分支注释与本说明中出现；初始 workspace（`main`）的代码注释已清除这些提示。
