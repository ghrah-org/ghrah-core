---
name: ability-package-development-guide
description: 使用 ghrah ability 从源码制作 ZIP，在桌面导入，启用 Skill 并核对授权。
metadata:
  title: Ability 包开发指南
  tags: [ability, guide, package]
---

# 从源码交付一个 Ability

先用 `ghrah ability --help` 确认有四个作者命令。以下流程适用于工具链 0.3.0a9 和配套的 ghrah-ability-format。作者环境使用 Python 3.15，无需实例、Core、Kernel 或操作自身的运行依赖。不要传旧参数 `--python`。

## 制作和检查

在空目录创建混合示例。只写说明时省去 `--template mixed`。已有源码从第二条命令开始，用自己的目录替换示例目录。先检查工作区改动，生成清单会重新排版 YAML，可能去掉注释。

```sh
ghrah ability init demo.units --template mixed
ghrah ability build demo.units
ghrah ability build demo.units --check
ghrah ability pack demo.units --output demo.units-1.0.0.zip
ghrah ability verify demo.units-1.0.0.zip
```

- 在 `ability.yaml` 维护 `identity`、标题和描述。用稳定的命名空间、包名与三段版本。发布后修改内容要提升版本。提交生成的 v2 清单，避免手写 `members`。
- 在 `skills/<名称>/SKILL.md` 写名称、描述与正文。把参考资料放在该技能的 `references/`，把素材放在 `assets/`。脚本执行需要额外许可。
- 在 `operations/<键>.py` 用字面量声明 `TITLE`、`SUMMARY`，按模板定义拒绝额外字段的 Input、Output 和异步 execute。复杂模型按提示提供明确的 INPUT_SCHEMA 和 OUTPUT_SCHEMA。静态检查不会导入 Python。
- CI 直接运行 `build --check`，失败时检查成员差异并让作者重新生成。先运行写入式构建会掩盖漂移。ZIP 输出须在源码目录外且尚不存在。核对清单、文件列表和实际内容，排除凭据、环境目录及安装锁。
- 裸 Skill 可直接打包，身份由导入文件名推导。MCP 用 `--template mcp` 生成单文件声明，服务配置与发现留给目标环境，包内不放连接地址或密钥。

## 导入与试用

先核对来源及 `zip_digest`。在 Agent 的项目工作台打开实例管理，选择能力管理 → 导入能力包 → 导入并安装。用 `package_digest` 核对安装回执。返回小九的技能面板启用长度换算，请小九搜索并加载指南，换算 3 米并说明依据。停用技能可以撤回读取许可。

导入不会自动开放 Python。操作未装配时不要绕过检查。管理员应在隔离环境审查代码和运行依赖，按成员、版本与精确安装摘要核准执行，再给目标 Agent 授权并绑定。只读声明无法隔离进程内代码。验证结束后撤销授权。不要把算对结果当作操作已执行的证据，核对工具调用与返回值。
