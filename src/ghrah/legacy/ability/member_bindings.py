"""从实例成员池派生可用的工具别名，不保留第二份绑定事实。"""

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence

from ghrah.legacy.ability.binding_policy import validate_alias
from ghrah.legacy.ability.records import ToolRef, qualified_member_name, runtime_member_name
from ghrah.legacy.ability.system_entries import SYSTEM_ENTRIES
from ghrah.legacy.errors import CoreError


def member_package(entry: Mapping) -> str:
    """从实例成员记录还原完整能力包名。"""
    namespace, name = entry.get("namespace", ""), entry.get("name", "")
    return f"{namespace}.{name}" if namespace and name and namespace != name else namespace or name


def member_label(entry: Mapping) -> str:
    """生成用于显式报错的成员版本标识。"""
    package = member_package(entry)
    version = entry.get("version")
    label = version if isinstance(version, str) and version else "缺失版本"
    member = entry.get("member", "未知成员")
    return f"{package}@{label}/{member}"


def bound_member_ref(entry: Mapping) -> ToolRef:
    """把已绑定成员记录转换成运行时精确引用。"""
    package = member_package(entry)
    version = entry.get("version")
    if not isinstance(version, str) or not version:
        raise CoreError(
            "BOUND_MEMBER_MISSING", f"绑定的能力成员缺失：{member_label(entry)}（缺少有效版本）"
        )
    try:
        return ToolRef(package, version, runtime_member_name(package, entry["member"]))
    except (CoreError, KeyError, TypeError) as exc:
        raise CoreError(
            "BOUND_MEMBER_MISSING", f"绑定的能力成员缺失：{member_label(entry)}（成员标识无效）"
        ) from exc


def member_revision(agent_id: str, members: Iterable[Mapping]) -> str:
    """按实例和持久成员事实生成修订，排除目录版本列表等运行时投影。"""
    rows = [
        (
            member_package(row),
            qualified_member_name(member_package(row), row["member"]),
            row.get("version") or "",
            row.get("type"),
            row.get("ability_type"),
            row.get("data") or {},
            row.get("axes") or {},
        )
        for row in members
    ]
    encoded = json.dumps([agent_id, rows], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def check_member_revision(agent_id: str, members: Iterable[Mapping], expected: str) -> str:
    """防止旧页面覆盖授权、管理员决定或工具别名。"""
    if not isinstance(expected, str) or not expected:
        raise CoreError("INVALID_ARGUMENT", "请读取成员列表并提交成员修订")
    if expected != member_revision(agent_id, members):
        raise CoreError("REVISION_CONFLICT", "实例成员已变化，请重新核对授权和工具名")
    return expected


def is_member_bound(entry: Mapping) -> bool:
    """直接读取成员 axes，绑定状态不来自其他表或缓存。"""
    axes = entry.get("axes")
    return isinstance(axes, Mapping) and axes.get("bind") is True


def _tool_candidate(ref: ToolRef) -> bool:
    return ref not in SYSTEM_ENTRIES and ref.member != "conversation"


def derived_aliases(
    refs: Sequence[ToolRef],
    *,
    reserved: Iterable[str] = (),
    completion: Callable[[ToolRef], bool] | None = None,
) -> dict[ToolRef, str]:
    """为绑定工具派生互不冲突的默认模型名。"""
    result: dict[ToolRef, str] = {}
    used = set(reserved)
    ordered = sorted(refs, key=lambda item: (item.package, item.version, item.member))
    for ref in ordered:
        if not _tool_candidate(ref):
            continue
        preferred = ref.member.rsplit(".", 1)[-1]
        qualified = re.sub(r"[^A-Za-z0-9_-]", "_", f"{ref.package}_{ref.member}").strip("_-")
        if not qualified:
            qualified = "tool"
        if len(qualified) > 64:
            qualified = f"{qualified[:55]}_{hashlib.sha1(qualified.encode()).hexdigest()[:8]}"
        chosen = None
        for base in (preferred, qualified):
            suffix = 1
            while True:
                name = base if suffix == 1 else f"{base[:60]}_{suffix}"
                if name not in used:
                    try:
                        validate_alias(
                            name, ref, turn_completion=bool(completion and completion(ref))
                        )
                    except CoreError:
                        pass
                    else:
                        chosen = name
                        break
                suffix += 1
                if suffix > len(used) + 2:
                    break
            if chosen is not None:
                break
        if chosen is None:
            raise CoreError("TOOL_NAME_CONFLICT", "无法为绑定工具派生默认名称")
        used.add(chosen)
        result[ref] = chosen
    return result


def materialize_tools(entry: dict) -> dict[str, dict]:
    """只在写事务内登记别名，空集合表示已授权但未选择默认工具。"""
    return entry["axes"].setdefault("tools", {})


def effective_tools(entry: dict) -> dict[str, dict]:
    """读取该成员的持久别名，撤销后不得自动重建。"""
    if not is_member_bound(entry) or not _tool_candidate(bound_member_ref(entry)):
        return {}
    return entry["axes"].get("tools", {})
