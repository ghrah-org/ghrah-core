# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""以提取前的主线输出约束真实 Core 安装入口。"""

from pathlib import Path

import pytest
from fixtures.format_cases import CASES, GENERATED, expected, write_case
from ghrah.legacy.ability.package.import_mcp import McpDeclaration
from ghrah.legacy.ability.package.installer import prepare_archive
from ghrah.legacy.ability.package.yaml_input import load_yaml
from ghrah.legacy.errors import CoreError


@pytest.mark.parametrize("case", CASES)
def test_core_import(tmp_path: Path, case: str) -> None:
    """主线兼容检查覆盖清单、目录摘要、MCP 声明和错误码。"""
    path = write_case(tmp_path, case)
    try:
        package = prepare_archive(path, tmp_path / "unpacked", path.name)
    except CoreError as exc:
        assert expected(case) == {"error": exc.code}
        return
    if isinstance(package, McpDeclaration):
        assert expected(case) == {"declaration": package.server}
        return
    raw = (package.source / "ability.yaml").read_bytes().decode()
    if case == "source":
        assert raw == GENERATED
    doc = load_yaml(raw)
    assert doc["schema_version"] == "2"
    assert expected(case) == {
        "members": doc["members"],
        "package_digest": package.lock.package_digest,
    }
