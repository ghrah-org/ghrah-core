"""用部署指定的 MCP 服务生成 Ability 快照。"""

import hashlib
import re
from collections.abc import Collection

import yaml
from ghrah.legacy.ability.package.definition import (
    AbilityDefinition,
    parse_definition,
)
from ghrah.legacy.ability.package.errors import ManifestValidationError
from mcp.types import Tool

from .mcp_declaration import RESERVED, McpDeclaration
from .mcp_declaration import read_mcp_declaration as read_mcp_declaration


def _tool_key(name: str, used: Collection[str]) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "mcp_tool"
    if not key[0].isalpha() or key in RESERVED:
        key = "mcp_" + key
    if len(key) > 64 or key in used:
        key = key[:54] + "__" + hashlib.sha256(name.encode()).hexdigest()[:8]
    if key in used:
        raise ManifestValidationError("MCP 工具键重复")
    return key


def create_mcp_snapshot(declaration: McpDeclaration, tools: list[Tool]) -> AbilityDefinition:
    """把服务发现的工具写为来源为 MCP 的 Operation。"""
    if not tools or len({tool.name for tool in tools}) != len(tools):
        raise ManifestValidationError("MCP 服务没有工具或返回了重复的工具名")
    operations = {}
    for tool in sorted(tools, key=lambda item: item.name):
        member = {"server": declaration.server, "tool": tool.name}
        if tool.annotations and tool.annotations.read_only_hint:
            member["read_only"] = True
        operations[_tool_key(tool.name, operations.keys())] = {
            "title": tool.title or tool.name,
            "description": tool.description or tool.title or tool.name,
            "input_schema": tool.input_schema,
            "output_schema": tool.output_schema or {},
            "mcp": member,
            "tags": sorted({"mcp", declaration.server}),
            "effects": ["net:request"],
            "permissions": {"net_access": True},
            "execution": {
                "mode": "request",
                "timeout_ms": 300000,
                "cancellation": "unsupported",
                "on_revoke": "drain",
                "retry": "never",
            },
        }
    document = {
        **declaration.header,
        "schema_version": "1",
        "members": {"operations": operations, "skills": {}},
    }
    legacy = parse_definition(yaml.safe_dump(document), source=declaration.filename)
    document.update(
        schema_version="2", members=[member.to_wire() for member in legacy.to_members()]
    )
    text = yaml.safe_dump(document, sort_keys=True, allow_unicode=True)
    result = parse_definition(text, source=declaration.filename)
    (declaration.source / "ability.yaml").write_text(text, encoding="utf-8", newline="\n")
    return result
