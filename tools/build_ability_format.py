# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""从 Core 的同一份静态源码独立生成作者 wheel，可对照已交付的 Core wheel。"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "ghrah/legacy/ability/package"
AUTHOR = "ghrah_ability_format"
CONFIG = ROOT / "tools/ability-format.toml"
LOCK = ROOT / "tools/ability-format-linux-x86_64.txt"
CONSTRAINTS = ROOT / "uv-build-constraints.txt"
MODULES = (
    "__init__",
    "archive",
    "authoring",
    "content_validation",
    "definition",
    "digest",
    "errors",
    "import_models",
    "import_source",
    "mcp_declaration",
    "member",
    "member_tables",
    "operation_schema",
    "paths",
    "schema_fields",
    "yaml_input",
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check(wheel: Path, files: dict[str, str], *, core: bool) -> None:
    prefix = PACKAGE if core else AUTHOR
    with ZipFile(wheel) as archive:
        if not core:
            entries = {n for n in archive.namelist() if ".dist-info/" not in n}
            if entries != {f"{AUTHOR}/{name}" for name in files}:
                raise ValueError("独立 wheel 含非预期文件")
            if not any(n.endswith("/licenses/LICENSES/Apache-2.0.txt") for n in archive.namelist()):
                raise ValueError("作者 wheel 缺少许可")
        for name, digest in files.items():
            if _sha(archive.read(f"{prefix}/{name}")) != digest:
                raise ValueError(f"{wheel.name} 静态规则不一致: {name}")


def main() -> None:
    """构建可复验的独立制品，并输出规则清单和来源摘要。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--core-wheel", type=Path)
    args = parser.parse_args()
    dest = args.out.absolute()
    if dest.exists() or dest.is_symlink():
        parser.error("输出目录已存在")
    source = None
    if (ROOT / ".git").exists():
        dirty = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)
        if not dirty:
            source = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
            ).strip()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as work:
        folder = Path(work)
        project = folder / "project"
        output = folder / "release"
        package = project / AUTHOR
        package.mkdir(parents=True)
        shutil.copytree(ROOT / "LICENSES", project / "LICENSES")
        shutil.copyfile(CONFIG, project / "pyproject.toml")
        files = {}
        for module in MODULES:
            name = f"{module}.py"
            data = (ROOT / "src" / PACKAGE / name).read_bytes()
            files[name] = _sha(data)
            (package / name).write_bytes(data)
        subprocess.run(
            [
                "uv",
                "build",
                "--offline",
                "--no-sources",
                "--no-create-gitignore",
                "--wheel",
                "--python",
                sys.executable,
                "--build-constraints",
                CONSTRAINTS,
                "--out-dir",
                output,
                ".",
            ],
            cwd=project,
            check=True,
            env=dict(os.environ, SOURCE_DATE_EPOCH="315532800", UV_PYTHON_DOWNLOADS="never"),
        )
        (wheel,) = output.glob("*.whl")
        _check(wheel, files, core=False)
        if args.core_wheel:
            _check(args.core_wheel, files, core=True)
        shutil.copyfile(LOCK, output / LOCK.name)
        receipt = {
            "source": source,
            "project": tomllib.loads(CONFIG.read_text(encoding="utf-8"))["project"],
            "wheel": wheel.name,
            "wheel_sha256": _sha(wheel.read_bytes()),
            "core_wheel_sha256": _sha(args.core_wheel.read_bytes()) if args.core_wheel else None,
            "source_files": files,
            "source_sha256": _sha(json.dumps(files, sort_keys=True).encode()),
            "build_constraints_sha256": _sha(CONSTRAINTS.read_bytes()),
            "project_sha256": _sha(CONFIG.read_bytes()),
            "linux_lock_sha256": _sha(LOCK.read_bytes()),
        }
        (output / "receipt.json").write_text(
            json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        output.rename(dest)
        print(dest / wheel.name)


if __name__ == "__main__":
    main()
