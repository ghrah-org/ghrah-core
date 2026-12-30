# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""独立于两个被测安装物的输入与预期结果。"""

import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo

DATA = json.loads(Path(__file__).with_name("ability_format.json").read_bytes())
SOURCE = DATA["source"]
GENERATED = DATA["generated"]
EXPECTED = DATA["expected"]
OP = "operations/convert.py"
INDEX = "ability.yaml"
PYTHON = SOURCE[OP]
BUILT = {**SOURCE, INDEX: GENERATED}
EDIT = PYTHON.replace("metres: int", "metres: str")
MCP = """format: ghrah.ability-definition
schema_version: '2'
origin: mcp
identity: {namespace: mcp, name: demo, version: 1.0.0}
title: 演示
description: 仅检查声明
mcp: {server: demo}
"""
CASES = {
    "source": SOURCE,
    "v2": BUILT,
    "stale": {**BUILT, OP: EDIT},
    "regenerated": {**SOURCE, OP: EDIT},
    "no_execution": {**SOURCE, OP: 'raise RuntimeError("不应执行作者代码")\n' + PYTHON},
    "missing_dependency": {**SOURCE, OP: "import pint\n" + PYTHON},
    "crlf": {k: v.replace("\n", "\r\n") for k, v in SOURCE.items()},
    "skill": {
        "SKILL.md": SOURCE["skills/unit-guide/SKILL.md"],
        "references/example.md": "1 m = 100 cm\n",
    },
    "mcp": {INDEX: MCP},
    "duplicate": {**SOURCE, INDEX: SOURCE[INDEX] + "title: 重复\n"},
    "reserved": {**SOURCE, INDEX: SOURCE[INDEX].replace("namespace: demo", "namespace: ghrah")},
    "missing_file": {k: v for k, v in BUILT.items() if k != OP},
    "complex": {
        **SOURCE,
        OP: PYTHON.replace("Input(BaseModel)", 'Input(BaseModel, extra="forbid")'),
    },
}


def write_case(folder: Path, case: str) -> Path:
    """创建固定文件名和时间戳的单一归档。"""
    name = {"skill": "demo.guide", "mcp": "mcp.demo"}.get(case, "demo.units")
    path = folder / f"{name}.zip"
    with ZipFile(path, "w") as z:
        for key, value in CASES[case].items():
            z.writestr(ZipInfo(key), value)
    return path


def expected(case: str) -> dict:
    """保留安装器接受过期清单的已有行为。"""
    if case in {"duplicate", "reserved", "missing_file", "complex"}:
        return {"error": "INVALID_PACKAGE"}
    if case == "mcp":
        return {"declaration": "demo"}
    row = EXPECTED.get(case, EXPECTED["source"])
    return {**row, "package_digest": EXPECTED["digests"].get(case, row["package_digest"])}
