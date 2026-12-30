# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""仅处理静态 MCP 服务引用，工具发现由运行时完成。"""

from dataclasses import dataclass
from pathlib import Path

from .definition import AbilityIdentity
from .errors import ManifestValidationError

RESERVED = {"search_tools", "describe_tool", "execute_tool", "run_script"}


@dataclass(frozen=True, slots=True)
class McpDeclaration:
    """上传包内的 MCP 声明，服务名由 Core 部署配置解析。"""

    source: Path
    header: dict
    server: str
    filename: str


def read_mcp_declaration(source: Path, header: dict, filename: str) -> McpDeclaration:
    """校验声明头和包内容，成员由服务重新发现。"""
    if {item.relative_to(source).as_posix() for item in source.rglob("*")} != {"ability.yaml"}:
        raise ManifestValidationError("MCP 声明包只能包含 ability.yaml")
    if header.get("format") != "ghrah.ability-definition" or header.get("schema_version") not in {
        "1",
        "2",
    }:
        raise ManifestValidationError("MCP 声明只支持 v1 与 v2")
    expected = {"format", "schema_version", "origin", "identity", "title", "description", "mcp"}
    if set(header) - {"members"} != expected or not all(
        isinstance(header[field], str) and header[field].strip()
        for field in ("title", "description")
    ):
        raise ManifestValidationError("MCP 声明头无效")
    identity = AbilityIdentity.model_validate(header["identity"])
    declared = header["mcp"]
    if (
        identity.namespace != "mcp"
        or not identity.name
        or not isinstance(declared, dict)
        or declared.keys() != {"server"}
        or not isinstance(declared["server"], str)
        or not declared["server"].strip()
    ):
        raise ManifestValidationError("MCP 声明需要明确的包名和服务名")
    header = {key: value for key, value in header.items() if key != "members"}
    return McpDeclaration(source, header, declared["server"], filename)
