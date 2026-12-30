# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""作者侧只读接口。目录规范化、清单生成和 ZIP 解包只写临时副本。"""

import shutil
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from .archive import DEFAULT_LIMITS, MAX_TREE_DEPTH, ArchiveLimits, detect_format, extract_package
from .content_validation import read_file, validate_content, validate_index, validate_namespace
from .digest import collect_files, tree_digest
from .errors import ManifestValidationError
from .import_source import INDEX, _locate, prepare_source, rebuild_source
from .mcp_declaration import McpDeclaration
from .paths import ensure_portable_tree, is_link
from .schema_fields import V1_SEMVER_PATTERN
from .yaml_input import field_differences, load_yaml


@dataclass(frozen=True, slots=True)
class FormatResult:
    """规范化定义、文件摘要、清单差异与静态分析说明。MCP 只返回声明。"""

    manifest: str
    files: dict[str, str]
    package_digest: str | None
    differences: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()
    server: str | None = None

    def require_current(self) -> None:
        """清单缺失或与推导结果不一致时拒绝继续交付。"""
        if self.differences:
            raise ManifestValidationError(f"{INDEX} 清单过期或缺失: {', '.join(self.differences)}")


def _inspect(folder: Path, filename: str, *, regenerate: bool) -> FormatResult:
    notes: list[str] = []
    root = folder if regenerate else _locate(folder)
    index = root / INDEX
    original = index.read_bytes() if regenerate and index.is_file() else None
    if regenerate:
        prepared = rebuild_source(root, filename, notes)
    else:
        prepared = prepare_source(root, filename)
    files = collect_files(root)
    manifest = index.read_bytes().decode("utf-8")
    if isinstance(prepared, McpDeclaration):
        if regenerate and not V1_SEMVER_PATTERN.fullmatch(prepared.header["identity"]["version"]):
            raise ManifestValidationError("MCP 版本须为三段数字")
        return FormatResult(
            manifest,
            files,
            None,
            diagnostics=("只检查 MCP 声明，未执行工具发现",),
            server=prepared.server,
        )
    _, definition = prepared
    validate_namespace(definition)
    validate_index(definition, files)
    validate_content(definition, partial(read_file, root, files), operations=True)
    differences = ()
    if regenerate:
        old = load_yaml(original.decode("utf-8-sig")) if original else None
        differences = tuple(field_differences(old, load_yaml(manifest))) if old else (INDEX,)
    return FormatResult(manifest, files, tree_digest(files), differences, tuple(notes))


def _snapshot(source: Path, folder: Path, limits: ArchiveLimits) -> None:
    if is_link(source) or not source.is_dir():
        raise ManifestValidationError("源包根必须为普通目录")
    total = 0
    for count, (relative, path) in enumerate(ensure_portable_tree(source, check_text=False), 1):
        size = path.stat().st_size
        total += size
        if (
            count > limits.max_entries
            or size > limits.max_file_bytes
            or total > limits.max_total_bytes
            or relative.count("/") > MAX_TREE_DEPTH
        ):
            raise ManifestValidationError(f"{relative}: 源包超出文件或目录预算")
        dest = folder / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)


def build_source(source: Path, *, limits: ArchiveLimits = DEFAULT_LIMITS) -> FormatResult:
    """从包根重建 v2，返回拟写入的清单与差异。原目录始终只读。"""
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        _snapshot(source, folder, limits)
        if _locate(folder) != folder:
            raise ManifestValidationError("请选择实际的能力包根目录")
        if (folder / "SKILL.md").is_file():
            raise ManifestValidationError(
                "裸 Skill 可直接归档，重建清单请先整理为 skills/<名称>/SKILL.md"
            )
        return _inspect(folder, f"{source.absolute().name}.zip", regenerate=True)


def check_source(source: Path, *, limits: ArchiveLimits = DEFAULT_LIMITS) -> FormatResult:
    """从源码重建并拒绝过期清单，静态检查不导入作者模块。"""
    result = build_source(source, limits=limits)
    result.require_current()
    return result


def inspect_archive(archive: Path, *, limits: ArchiveLimits = DEFAULT_LIMITS) -> FormatResult:
    """按 Core 的清单优先策略预览 ZIP，不安装，不查询 MCP。"""
    with TemporaryDirectory() as temp:
        root = extract_package(archive, Path(temp), format=detect_format(archive), limits=limits)
        return _inspect(root, archive.name, regenerate=False)
