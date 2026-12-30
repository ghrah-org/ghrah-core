# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""从安装环境回放独立保存的样例。仅测试夹具按文件读取，不引入源码目录。"""

import json
import runpy
import sys
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

FIXTURE = Path(__file__).resolve().parents[1] / "tests/fixtures/format_cases.py"


def main() -> None:
    """检查独立安装、归档兼容性、静态重建以及过期清单诊断。"""
    if not sys.flags.isolated or not __debug__:
        raise SystemExit("请使用 python -I 运行，不能使用 -O")
    for name in ("ghrah", "ghrah_kernel", "mcp", "agentconf", "pint"):
        if find_spec(name):
            raise SystemExit(f"隔离环境中存在 {name}")
    from ghrah_ability_format.authoring import build_source, check_source, inspect_archive
    from ghrah_ability_format.errors import ManifestValidationError
    from ghrah_ability_format.yaml_input import load_yaml

    fixture = runpy.run_path(str(FIXTURE))
    cases = fixture["CASES"]
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        for case in cases:
            path = fixture["write_case"](folder, case)
            expected = fixture["expected"](case)
            try:
                result = inspect_archive(path)
            except ValueError as exc:
                assert expected == {"error": "INVALID_PACKAGE"} and str(exc), case
                continue
            if result.server:
                assert expected == {"declaration": result.server}, case
                assert result.package_digest is None
            else:
                assert expected == {
                    "members": load_yaml(result.manifest)["members"],
                    "package_digest": result.package_digest,
                }, case
            if case == "source":
                assert result.manifest == fixture["GENERATED"]
        source = folder / "demo.units"
        for name, content in cases["stale"].items():
            file = source / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_bytes(content.encode())
        index = source / "ability.yaml"
        before = index.stat().st_mtime_ns
        try:
            check_source(source)
        except ManifestValidationError as exc:
            assert "metres.type" in str(exc)
        else:
            raise AssertionError("未发现旧清单")
        assert index.stat().st_mtime_ns == before
        assert index.read_bytes() == fixture["GENERATED"].encode()
        rebuilt = build_source(source)
        assert rebuilt.package_digest == fixture["expected"]("regenerated")["package_digest"]
        index.write_bytes(rebuilt.manifest.encode())
        assert not check_source(source).differences
    packages = ["ghrah-ability-format", "pydantic", "pyyaml"]
    if find_spec("ghrah_toolchain"):
        packages.append("ghrah-toolchain")
    print(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "versions": {name: version(name) for name in packages},
                "cases": list(cases),
                "stale": rebuilt.differences,
                "rechecked": True,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
