# ghrah-core 开发约定

- 本仓维护 Core 的唯一源码。后续改动在 `main` 或派生分支实施。`migration/core` 保留导入树，旧仓各工作树中的 `ghrah-core/` 只作兼容回读。
- Python 模块名为 `ghrah`。`src/ghrah/` 维护执行、消息、能力、持久化与服务接口，`protocol/` 维护能力和历史查询协议，`web/` 提供可选能力界面。项目、Room 和 Workspace 事实由 Agent 应用维护。内核监督、服务编排和 UI 宿主分别归 Kernel、Service Manager 和 Observer。
- 保留 [Core 包](ghrah/recipe.toml)、[能力 Web 包](web/ghrah/recipe.toml)、[能力服务](core-abilities.toml)的身份与依赖约束。数据目录、用户数据库、能力安装根及授权不随程序归档交付。修改数据版本时说明兼容与恢复条件。
- 修改公开接口时同步核对 [Python 清单](src/ghrah/contracts/python-api-v1.json)、[消费样本](src/ghrah/contracts/python-cases-v1.json)与实际应用导入。协议改动须运行 Python 与 Node 双侧测试。无界面启动不得加载 Observer。Web 只依赖宿主类型，复用宿主的 Vue。
- 使用 uv、CPython 3.15、Node 26 和 pnpm 12。公开 Python 函数带类型与中文说明。生产文件上限 600 行，测试文件上限 800 行。文档及提交描述使用中文，提交遵循 Conventional Commits。
- 先运行 `ruff check .`、`ruff format --check .`。按 [README](README.md) 在干净检出中离线交付，检查回执、安装态测试、历史协议及无界面和有界面两种装配。程序内容有变化就提高相应包的修订号，保留旧包和旧锁。发行选版、平台重放与升级验收归发行仓。

## 版权与 SPDX

- 按 [README](README.md#许可与署名) 保留原署名。新增源码优先在文件头写明真实的 `SPDX-FileCopyrightText` 和 `SPDX-License-Identifier`。不能写注释时用相邻的 `.license` 文件或 [REUSE.toml](REUSE.toml) 中的明确路径。不要从 Git 作者名推定版权归属。
- 引入或更新外部材料时核对出处、版本、许可、版权和适用的 NOTICE。保留上游声明，避免套用项目默认署名。同步核对包清单及 [LICENSE](LICENSE) 与 [标准许可副本](LICENSES/Apache-2.0.txt)，在仓库根运行 `reuse lint`。
