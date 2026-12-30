# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""作者侧检查只读副本、清单重建、路径和资源边界。"""

from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest
import yaml
from fixtures.format_cases import (
    BUILT,
    CASES,
    GENERATED,
    INDEX,
    OP,
    PYTHON,
    SOURCE,
    expected,
    write_case,
)
from ghrah.legacy.ability.package.archive import ArchiveError, ArchiveLimits
from ghrah.legacy.ability.package.authoring import build_source, check_source, inspect_archive
from ghrah.legacy.ability.package.errors import ManifestValidationError
from ghrah.legacy.ability.package.yaml_input import load_yaml


def _directory(tmp_path: Path, data: dict[str, str]) -> Path:
    root = tmp_path / "demo.units"
    for rel, text in data.items():
        file = root / rel
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(text.encode())
    return root


def _state(root: Path):
    return {
        p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in root.rglob("*")
    }


@pytest.mark.parametrize("case", CASES)
def test_static_archive(tmp_path: Path, case: str) -> None:
    """ZIP 预览遵守原导入语义。"""
    path = write_case(tmp_path, case)
    if "error" in expected(case):
        with pytest.raises(ValueError):
            inspect_archive(path)
        return
    result = inspect_archive(path)
    if result.server:
        assert result.package_digest is None and expected(case) == {"declaration": result.server}
    else:
        assert expected(case) == {
            "members": load_yaml(result.manifest)["members"],
            "package_digest": result.package_digest,
        }


@pytest.mark.parametrize("case", ["source", "crlf", "missing_dependency", "no_execution", "v2"])
def test_generate_without_side_effects(tmp_path: Path, case: str) -> None:
    """带异常或未安装依赖的入口不执行，规范化不改变原文和时间戳。"""
    root = _directory(tmp_path, CASES[case])
    before = _state(root)
    result = build_source(root)
    assert result.manifest == GENERATED
    assert result.package_digest == expected(case)["package_digest"]
    if case == "v2":
        assert check_source(root) == result and not result.differences
    else:
        with pytest.raises(ManifestValidationError, match="清单过期或缺失"):
            check_source(root)
    assert _state(root) == before


def test_stale_rebuild(tmp_path: Path) -> None:
    """读取旧清单后必须重新推导模型并指出精确差异。"""
    root = _directory(tmp_path, CASES["stale"])
    before = _state(root)
    result = build_source(root)
    assert result.differences == ("members[0].data.input_schema.properties.metres.type",)
    assert result.package_digest == expected("regenerated")["package_digest"]
    with pytest.raises(ManifestValidationError, match="metres.type"):
        check_source(root)
    assert _state(root) == before
    (root / INDEX).write_bytes(result.manifest.encode())
    assert not check_source(root).differences


def test_semantic_difference(tmp_path: Path) -> None:
    """映射排版可变，类型、成员顺序和成员缺失不可忽略。"""
    root = _directory(tmp_path, {**BUILT, INDEX: "# 注释\n" + GENERATED})
    assert not check_source(root).differences
    doc = load_yaml(GENERATED)
    index = root / INDEX
    index.write_bytes(yaml.safe_dump(doc, sort_keys=True).encode())
    assert not check_source(root).differences
    for members in (doc["members"][::-1], doc["members"][:1], []):
        index.write_bytes(yaml.safe_dump({**doc, "members": members}).encode())
        with pytest.raises(ManifestValidationError, match="members"):
            check_source(root)
    index.write_bytes(GENERATED.replace("expose: true", "expose: 1").encode())
    with pytest.raises(ManifestValidationError, match="expose"):
        check_source(root)


def test_bare_skill(tmp_path: Path) -> None:
    """裸包可直接导入，不能只写清单而留下错误的正文路径。"""
    root = _directory(tmp_path, CASES["skill"])
    before = _state(root)
    with pytest.raises(ManifestValidationError, match="裸 Skill"):
        build_source(root)
    assert _state(root) == before


def test_upgrade_and_missing_index(tmp_path: Path) -> None:
    """无清单时按目录身份生成，已有旧清单则保留头并提示升级。"""
    root = _directory(tmp_path, SOURCE)
    (root / INDEX).unlink()
    result = build_source(root)
    assert result.differences == (INDEX,)
    assert load_yaml(result.manifest)["identity"] == {
        "namespace": "demo",
        "name": "units",
        "version": "0.1.0",
    }
    assert not (root / INDEX).exists()
    raw = SOURCE[INDEX] + "format: ghrah.ability-definition\nschema_version: '1'\nmembers: {}\n"
    (root / INDEX).write_bytes(raw.encode())
    with pytest.raises(ManifestValidationError, match="schema_version"):
        check_source(root)
    assert build_source(root).manifest == GENERATED


@pytest.mark.parametrize("case", ["duplicate", "reserved", "complex"])
def test_invalid_input_unchanged(tmp_path: Path, case: str) -> None:
    """构建失败也不能修改原始输入。"""
    root = _directory(tmp_path, CASES[case])
    before = _state(root)
    with pytest.raises(ValueError):
        build_source(root)
    assert _state(root) == before


def test_diagnostics(tmp_path: Path) -> None:
    """错误须指向声明文件、缺失入口或可选的显式索引。"""
    root = _directory(tmp_path, CASES["complex"])
    with pytest.raises(ValueError, match="operations/convert.py: Input.*INPUT_SCHEMA"):
        build_source(root)
    for invalid in ("invalid: [", "unknown: 1", "title: a\ntitle: b"):
        (root / INDEX).write_bytes(invalid.encode())
        with pytest.raises(ValueError):
            build_source(root)
    with pytest.raises(ValueError, match="operations/convert.py"):
        inspect_archive(write_case(tmp_path, "missing_file"))


def test_ambiguous_identity(tmp_path: Path) -> None:
    """无头源码不猜测歧义身份，允许显式声明。"""
    root = _directory(tmp_path, SOURCE)
    target = root.rename(tmp_path / "demo.units.unknown")
    assert build_source(target).manifest == GENERATED
    (target / INDEX).unlink()
    with pytest.raises(ValueError, match="identity"):
        build_source(target)


def test_skill_resource(tmp_path: Path) -> None:
    """资源字节变化既改变声明的摘要，也改变整包摘要。"""
    ref = "skills/unit-guide/references/unit.md"
    root = _directory(tmp_path, {**SOURCE, ref: "一米"})
    result = build_source(root)
    (root / INDEX).write_bytes(result.manifest.encode())
    assert not check_source(root).differences
    (root / ref).write_text("三米", encoding="utf-8")
    changed = build_source(root)
    assert changed.package_digest != result.package_digest
    assert any(key.endswith(".references.unit.digest") for key in changed.differences)


def test_explicit_index(tmp_path: Path) -> None:
    """声明优先，静态可推导的模型要额外核对，复杂模型保留诊断。"""
    schema = load_yaml(GENERATED)["members"][0]["data"]["input_schema"]
    explicit = f"INPUT_SCHEMA = {schema!r}\n"
    root = _directory(tmp_path, {**BUILT, OP: explicit + PYTHON})
    assert not check_source(root).diagnostics
    (root / OP).write_text(explicit + CASES["complex"][OP], encoding="utf-8")
    assert "仅检查显式索引" in check_source(root).diagnostics[0]
    (root / OP).write_text(explicit + CASES["stale"][OP], encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="convert.py: INPUT_SCHEMA"):
        build_source(root)


def test_mcp_declaration(tmp_path: Path) -> None:
    """MCP 作者侧只检查声明，拒绝自带工具快照。"""
    root = _directory(tmp_path, CASES["mcp"])
    assert check_source(root).server == "demo"
    (root / INDEX).write_text(CASES["mcp"][INDEX] + "members: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="快照"):
        build_source(root)


def test_path_and_limits(tmp_path: Path) -> None:
    """拒绝超限、大小写重名和链接，外部目标保持原状。"""
    root = _directory(tmp_path, SOURCE)
    with pytest.raises(ValueError, match="预算"):
        build_source(root, limits=ArchiveLimits(max_entries=1))
    other = root / "ABILITY.yaml"
    if not other.exists():
        other.touch()
        with pytest.raises(ValueError, match="路径冲突"):
            build_source(root)
        other.unlink()
    outside = tmp_path / "original"
    outside.write_bytes(b"abc\r\n")
    try:
        (root / "link.md").symlink_to(outside)
    except OSError:
        pytest.skip("平台不允许创建符号链接")
    with pytest.raises(ValueError, match="链接"):
        build_source(root)
    assert outside.read_bytes() == b"abc\r\n"


@pytest.mark.parametrize("case", ["link", "parent", "size", "casefold"])
def test_zip_boundaries(tmp_path: Path, case: str) -> None:
    """解包阶段拒绝危险路径、链接与超限条目。"""
    path = write_case(tmp_path, "source")
    if case == "size":
        with pytest.raises(ArchiveError):
            inspect_archive(path, limits=ArchiveLimits(max_file_bytes=2))
        return
    with ZipFile(path, "a") as z:
        info = ZipInfo({"link": "other", "parent": "../other", "casefold": "ABILITY.yaml"}[case])
        if case == "link":
            info.external_attr = 0o120777 << 16
        z.writestr(info, "data")
    with pytest.raises(ValueError):
        inspect_archive(path)
