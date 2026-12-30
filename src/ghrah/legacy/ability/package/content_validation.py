# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""共用的入口、内容与资源摘要检查。"""

import hashlib
from collections.abc import Callable
from pathlib import Path

from .definition import AbilityDefinition
from .mcp_declaration import RESERVED
from .paths import check_relative_path, is_link


def validate_index(definition: AbilityDefinition, files: dict[str, str]) -> None:
    """确认清单引用与实际文件集匹配。"""
    expected = {"ability.yaml"}
    for key, operation in definition.operations.items():
        if operation.mcp is not None:
            continue
        if (
            key in RESERVED
            or operation.entry is None
            or operation.entry.path != f"operations/{key}.py"
        ):
            raise ValueError("Operation 键或实现路径无效")
        expected.add(operation.entry.path)
    for skill in definition.skills.values():
        expected.add(check_relative_path(skill.body.path, what="Skill 正文"))
        for resources in (skill.assets, skill.references, skill.scripts):
            expected.update(
                check_relative_path(item.path, what="Skill 资源") for item in resources.values()
            )
    if missing := expected - files.keys():
        raise ValueError(f"包缺少定义中声明的文件: {sorted(missing)}")
    for path in files.keys() - expected:
        top, _, rest = path.partition("/")
        if path.lower().endswith(".lock.yaml") or top in {
            "skills",
            "skill",
            "SKILL.md",
            "references",
            "assets",
            "scripts",
        }:
            raise ValueError("包包含额外的技能文件或安装记录")
        if top == "operations" and not (
            rest.startswith("_") and rest.endswith(".py") and "/" not in rest
        ):
            raise ValueError("包包含未声明的 Operation 文件")


def read_file(root: Path | None, files: dict[str, str], relative: str) -> bytes:
    """只读取已登记并且摘要匹配的内容。"""
    path = check_relative_path(relative, what="能力包文件")
    expected = files.get(path)
    if not expected:
        raise ValueError("能力包文件未登记")
    target = root
    if target is None or is_link(target):
        raise ValueError("能力包目录不可用")
    for segment in path.split("/"):
        target = target / segment
        if is_link(target):
            raise ValueError("能力包文件不可用")
    if not target.is_file():
        raise ValueError("能力包文件不可用")
    data = target.read_bytes()
    if f"sha256:{hashlib.sha256(data).hexdigest()}" != expected:
        raise ValueError("能力包文件摘要已改变")
    return data


def validate_content(
    definition: AbilityDefinition, read: Callable[[str], bytes], *, operations: bool
) -> None:
    """复核可读性、文本编码和资源大小及摘要。"""
    if operations:
        for operation in definition.operations.values():
            if operation.entry:
                read(operation.entry.path)
    for skill in definition.skills.values():
        read(skill.body.path).decode("utf-8")
        for resource in (
            *skill.assets.values(),
            *skill.references.values(),
            *skill.scripts.values(),
        ):
            data = read(resource.path)
            if resource.size is not None and len(data) != resource.size:
                raise ValueError("技能附件大小与声明不符")
            if resource.digest and f"sha256:{hashlib.sha256(data).hexdigest()}" != resource.digest:
                raise ValueError("技能附件摘要与声明不符")


def validate_namespace(definition: AbilityDefinition) -> None:
    """外部源码包不能冒用内建命名空间。"""
    if definition.identity.namespace in {"ghrah", "mcp"}:
        raise ValueError("用户导入不能占用发行版或 MCP 保留命名空间")
