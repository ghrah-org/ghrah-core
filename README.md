# ghrah-core

Core 负责 Agent 执行、消息、能力目录和持久化。Python 导入路径保留 `ghrah` 命名空间。运行不要求桌面或项目管理应用。能力管理界面通过单独的系统包提供。

## 内建能力的选择

新建对话型 Agent 时，可从 `ghrah.core@0.6.0` 单独授予 `conversation`。它允许支持对话的模型交付普通文本，不占工具名，也不能绑定别名。轮次会记录当次请求的对话授权，结算前再次核对。任务型 Agent 可以只用已授权并绑定的 `end_task` 完成任务。

同一版还提供分支查询 `branch_info`、折叠正文读取 `read_payload`、工具发现与转调 `search_tools`、`describe_tool`、`execute_tool`，以及默认绑定操作 `bind_member`、`unbind_member`。转调和绑定都需要目标本身已获授权。技能发现、加载和脚本执行继续使用 `ghrah.skill@0.1.0`，执行脚本还需部署许可。升级不会为旧 Agent 自动补授或切换版本。

## 修改实例授权

管理端用 `ability_inspect` 读取成员，项目端用 `project_agent_ability_list` 读取成员列表。两个结果中的 `revision` 对应同一 Agent 的成员快照。授权、撤权和整表更新都须提交读取时的非空字符串 `expected_revision`。管理端动作是 `ability_grant`、`ability_revoke`、`ability_members_update`，项目端动作是 `project_agent_ability_grant`、`project_agent_ability_revoke`、`project_agent_ability_update_members`。

从 Core 修订 25 开始，实例成员列表用 `allowed` 表示授权，Skill 的 `bind` 决定是否常驻模型请求。整表更新时，按需读取的 Skill 须保留 `visible: true`、`allowed: true` 和 `bind: false`。省略 `allowed` 时沿用 `bind`，旧记录中仅可见的成员不会获得权限。普通工具仍需绑定才能授权。

按需授权只允许搜索和读取本轮范围内的正文及声明文本资源，仍须分别授予 `search_skills` 与 `load_skill`。执行脚本还需要常驻绑定、执行入口和部署许可。撤权后同一轮的后续调用也会重新核对权限，先前返回的引用不能继续加载。

从修订 27 开始，只有同时声明 `ghrah.skill@0.1.0` 的搜索与加载工具、且当前 Agent 有可读技能时，Core 才为这两个系统入口增加使用指引。模型可按任务关键词搜索，检查 `in_load_scope`，按精确引用读取正文和所需参考资料，并把方法用于交付。说明与实际工具一起参与预算预检。无需重写已有助手的模板或系统提示。

从修订 28 开始，技能搜索按空白分隔关键词，各词都须出现在同一技能的标识、标题或描述中，顺序不限。空查询仍可浏览已授权技能，工具搜索沿用整段匹配。

整表更新可先传 `preview: true` 预览工具名。确认时提交原草稿和原修订，省略预览标志。Core 在写入事务中再次核对成员、授权和绑定。遇到 `REVISION_CONFLICT` 时保留草稿，重读并对照最新状态。撤权只匹配指定包、版本和成员。同名成员仅存在于其他版本时会返回 `ABILITY_VERSION_MISMATCH`。项目端无法移除管理员明确拒绝的成员或恢复其权限，须由管理员重新授权。

从修订 29 开始，受管模型步骤若有 ghrah.fs 的读取能力，会按当前投递向项目应用查询附件的工作区相对路径。已就绪的副本只传路径和读取提示，支持视觉的端点继续使用原生图片。原始消息保留 Room 引用，其他组合沿用原附件通道。

活动轮次可按需读取当前模型尝试的正文预览。预览随尝试结束而失效，不写入正式消息。旧工作进程仍可返回完整回复。

修订 30 的 Room 轮次详情可带 `model_steps`。按已采用的回执顺序，每批工具前的正文从首个调用的 `visible_text` 回读，`before_call` 指向该调用，无工具时为空。`thinking_summary` 仅收存公开摘要，最多 4096 字符，空串表示只有思考信号，null 表示无信号。摘要不加入模型上下文。旧回执继续按原格式读取，不改库表。

修订 33 的模型配置与历史查询支持 `reasoning_effort=max`。空值仍沿用端点默认。使用 Max 前须同步升级消费配置的模型进程。旧版无法解析包含 Max 的配置节点，回退前请恢复配套的升级前备份。

## 离线构建与安装验证

从独立仓的干净检出根目录执行。构建主机为 Linux x86_64，使用 CPython 3.15.2、uv、mei 和 Bubblewrap。将 `python3.15` 与 `mei` 加入 PATH。需要 Web 时另备 Node 26 和 pnpm 12。设置 `KERNEL_WHEEL` 为 Kernel 系统包修订 5 交付的 0.1.0a0 wheel 路径。构建脚本按摘要核验同名 wheel，运行依赖仍允许修订 4。`WHEELS` 为本地依赖目录。准备与 `uv-build-constraints.txt`、`tools/runtime-linux-x86_64.txt` 和 `tools/test-linux-x86_64.txt` 一致的本地 wheel 与离线缓存。Web 构建使用 `web/pnpm-lock.yaml` 锁定的离线依赖。Linux 运行锁使用 PyYAML 6.0.5。将 `OBSERVER_CLIENT` 指向已验收的 `ghrah_observer_client-0.1.0-py3-none-any.whl`，将 `OUTPUT` 设为尚不存在的输出目录。

```sh
uv run --offline --no-project --python 3.15.2 python -I -B tools/deliver.py \
  --kernel-wheel "$KERNEL_WHEEL" --wheelhouse "$WHEELS" --out "$OUTPUT" --with-web \
  --observer-client "$OBSERVER_CLIENT"
(cd "$OUTPUT" && sha256sum -c SHA256SUMS)
```

只验无界面运行包时去掉 `--with-web` 和 `--observer-client` 两个选项，此时不需要 Node 或 Observer。两个选项可单独启用。开发快照需显式指定 `--development`。两份配方也可以分别调用 `mei recipe build .` 和 `mei recipe build web`，用各自的 `--out` 指定不同目录。

脚本核验 Kernel 摘要、wheel 元数据、能力定义与依赖。在空环境安装运行依赖与两个 wheel，检查无桌面导入，再安装测试依赖运行完整 Python 测试。通过后输出系统包、Core wheel、服务定义、Python 接口清单、样本、mei 记录与 `receipt.json`。回执记录源码提交、目标、程序包修订、数据版本和文件摘要。

## 独立构建能力包静态规则

修订 31 起，Core 与作者库共用 [能力包规则](src/ghrah/legacy/ability/package)。Core 继续独立交付一个 wheel。作者库 `ghrah-ability-format` 使用单独的导入名 `ghrah_ability_format`，只有 Pydantic 与 PyYAML 两项直接依赖。无需安装 Core、Kernel、MCP SDK 或启动实例。

在仓库根用 CPython 3.15.2 和 uv 离线构建。准备上述构建缓存、[Linux 依赖锁](tools/ability-format-linux-x86_64.txt)中的 wheel 及两个不存在的绝对路径 `AUTHOR`、`ENV_DIR`。独立构建可以省略 `--core-wheel`。联合交付时传入同批 Core wheel，逐文件核对共享源码。输出包括 wheel、依赖锁和 `receipt.json`，回执记录源码和制品 SHA-256。只有干净检出才会记录源提交。

```sh
python3.15 -I -B tools/build_ability_format.py --out "$AUTHOR" \
  --core-wheel "$OUTPUT"/ghrah_core-*.whl
uv venv --offline --python 3.15.2 "$ENV_DIR"
uv pip install --offline --python "$ENV_DIR/bin/python" --no-index --require-hashes \
  --find-links "$WHEELS" -r "$AUTHOR/ability-format-linux-x86_64.txt"
uv pip install --offline --python "$ENV_DIR/bin/python" --no-index --no-deps \
  "$AUTHOR"/ghrah_ability_format-*.whl
uv pip check --python "$ENV_DIR/bin/python"
checker="$PWD/tools/check_ability_format.py"
(cd "$ENV_DIR" && bin/python -I -B "$checker")
```

[安装检查](tools/check_ability_format.py)从本仓读取固定的合成输入和预期结果，测试环境无需 pytest。调用方从 `ghrah_ability_format.authoring` 导入以下函数，参数均为 `pathlib.Path`。

- `build_source(包根)` 在临时副本重建 v2。返回的 `manifest` 为拟写入的 YAML，`differences` 列出差异字段，`diagnostics` 提示仅能核对显式索引的模型。调用方决定是否写回。裸 Skill 可直接归档，重建前先采用 `skills/<名称>/SKILL.md` 布局。
- `check_source(包根)` 重建并检查语义。清单缺失或过期时抛出 `ManifestValidationError`。两种目录调用都不写源树，`files` 和 `package_digest` 描述按拟生成清单规范化的副本。仅改变排版可能通过语义检查，但改变实际安装摘要。
- `inspect_archive(ZIP)` 按 Core 导入顺序预览，已有清单优先。使用它核对归档对应的目录摘要。判断清单是否与源码同步应使用 `check_source`。MCP 只检查声明并返回 `server`，不生成运行快照摘要。

静态检查不导入作者模块，也不验证部署依赖、工具注册、许可或授权。模型无法推导时可声明 `INPUT_SCHEMA`、`OUTPUT_SCHEMA`。可推导时显式索引须与模型一致。

## 独立运行协议测试

交付脚本在未安装客户端时验证拒绝 UI 的行为。指定客户端后还会核对首次登记和重复登记。另在仓库根目录安装刚交付的 wheel，运行 Node 对 Python 的历史查询测试。根目录锁只用于这组协议测试，Web 包保持独立。

```sh
uv venv --offline --python 3.15.2 .venv
uv pip install --offline --no-index --require-hashes --find-links "$WHEELS" \
  -r tools/runtime-linux-x86_64.txt
uv pip install --offline --no-deps "$KERNEL_WHEEL" "$OUTPUT"/ghrah_core-*.whl
uv pip check
pnpm install --offline --frozen-lockfile --ignore-scripts
pnpm run test:history-protocol
pnpm --dir web install --offline --frozen-lockfile --ignore-scripts
pnpm --dir web run build
```

## 应用接入

[Python 接口清单](src/ghrah/contracts/python-api-v1.json)列出了当前项目管理应用实际使用的模块和名称。列入清单的旧路径也在兼容范围内。[调用样本](src/ghrah/contracts/python-cases-v1.json)包含工具引用、参数校验、编码结果和错误码。两份文件随 wheel 安装，可通过 `importlib.resources.files("ghrah") / "contracts"` 读取。

在安装了 Core 的环境中执行以下只读检查。消费检查解析指定目录的静态导入，不加载应用源码。发行版检查由组合工程传入清单。

```sh
python -I tools/check_consumer.py "$AGENT_SOURCE"
python -I tools/check_distribution.py "$DISTRIBUTION"
```

当运行描述中的 `observer_publication` 缺失或为 null 时，Core 不加载 Observer。选择能力界面时，宿主在打开数据库前核验异步接口 `publish_ui(caller, configuration, arguments)`。独立客户端通过 `ghrah_observer_backend.publication` 兼容入口提供与 `ghrah_observer_client.publish_ui` 相同的函数，服务端安装代沿用原入口。缺少客户端或签名不兼容时拒绝启动。发布仍由客户端核实目标域和登记回执。

Web 使用 Observer 正式交付的[宿主类型 0.2.0](web/src/vendor/ghrah-observer-web-0.2.0.tgz)。更新时同步核对 `web/package.json`、Web 依赖锁与交付脚本固定的 SHA-256。Vue 由宿主的 `/shell/vue.js` 提供。

## 程序升级与数据

修订 34 在模型回执中分别保存端点返回的 `reasoning_content`、`reasoning` 文本和 `thinking_summary` 摘要。Room 详情只返回已采用的步骤，临时预览仅限当前模型尝试。思考字段不进入后续模型上下文。旧数据可以回读，旧版无法恢复含新字段的待采用回执，回退请恢复配套备份。

系统包 `ghrah-core` 0.3.0-alpha.0 修订 34 要求同一系列的 Kernel 0.1.0-alpha.0 修订至少为 4。可选包 `core-ability-web` 0.3.0-alpha.0 修订 6 提供 `ability.js` 和[随包图标](web/src/icons/manifest.json)。管理界面和项目应用须同步支持成员修订，旧客户端缺少修订参数时写入会被拒绝。能力服务定义为 [core-abilities.toml](core-abilities.toml)。

本次交付保持 `core.sqlite3` 数据版本 46。程序归档不带实例数据库、外部能力安装根或用户配置。升级沿用原有 `data_dir` 和 `ability_install_root`。切回旧组合前须确认其仍能读取当前数据，保留所有业务记录与授权。

## 许可与署名

本仓项目源码采用 [Apache-2.0](LICENSE)。[REUSE.toml](REUSE.toml) 沿用原仓的版权声明，文件头和相邻 `.license` 文件中的明确标注优先。外部依赖和随附材料各自保留上游许可。

本仓的 Git 历史保留了 chenxya、ChenXYA、AndrewY、YangBolin、pen-duo、xiaoke、Shuoxi、dev、gcw_Nw1A9fs8 的署名。完整贡献记录见 `git log`。此处按历史记录致谢，版权归各自权利人所有。

随仓的 [Observer 宿主类型归档](web/src/vendor/ghrah-observer-web-0.2.0.tgz)保留上游 Apache-2.0 许可，版本和完整性摘要见 [Web 依赖锁](web/pnpm-lock.yaml)。

应用入口采用 [Fluent UI System Color Icons](https://github.com/microsoft/fluentui-system-icons)。[图标清单与 MIT 许可](web/src/icons/Fluent-MIT.txt)位于包内的 `icons/` 目录。
