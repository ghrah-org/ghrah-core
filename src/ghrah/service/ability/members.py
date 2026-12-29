"""实例成员池应用服务：版本投影、整表校验与工具别名维护。"""

from dataclasses import asdict
from typing import Any
from uuid import uuid4

from ghrah.entity import ActionOutcome
from ghrah.entity.ability import (
    MEMBER_KEYS,
    is_member_granted,
    local_member,
    package_name,
    qualified_member,
)
from ghrah.legacy.ability.member_bindings import derived_aliases
from ghrah.legacy.ability.records import ToolRef
from ghrah.legacy.errors import CoreError
from ghrah.legacy.validation import identifier
from ghrah.ports.ability import InstanceMembersPort

MAX_MEMBERS = 300
MISSING_VERSION = "缺少有效版本，无法解析绑定成员"


def _ref(value: Any) -> dict[str, str]:
    """校验成员引用只含包、版本和成员三个字符串标识。"""
    if not isinstance(value, dict) or value.keys() != {"package", "version", "member"}:
        raise CoreError("INVALID_ARGUMENT", "能力成员必须包含包、版本与成员标识")
    if not all(isinstance(value[key], str) for key in ("package", "version", "member")):
        raise CoreError("INVALID_ARGUMENT", "能力成员必须包含包、版本与成员标识")
    return {key: value[key] for key in ("package", "version", "member")}


def _outcome(value: dict[str, Any], changed: bool = False) -> ActionOutcome:
    """把写操作标记转换为路由层可传递的效果信封。"""
    return ActionOutcome(value, "EFFECT_OCCURRED" if changed else "NO_EFFECT")


def _denied(row: dict) -> bool:
    axes = row.get("axes") or {}
    return axes.get("grant_source") == "admin" and axes.get("admin_denied") is True


def _identity(row: dict) -> tuple[str, str, str]:
    package = package_name(row.get("namespace", ""), row.get("name", ""))
    return package, qualified_member(package, row["member"]), row.get("version") or ""


class InstanceMembersService:
    """维护实例成员池的展示投影与整表替换；不直接访问数据库或目录对象。"""

    def __init__(self, members: InstanceMembersPort) -> None:
        """注入实例成员端口。"""
        self._members = members

    def snapshot(self, agent_id: str) -> list[dict[str, Any]]:
        """为同一实例上的局部修改读取成员快照。"""
        return self._members.snapshot(agent_id)

    def list_members(self, agent_id: str) -> ActionOutcome:
        """列出实例成员池的可见与绑定状态，以及可切换的版本。"""
        identifier(agent_id, "Agent 标识")
        items = []
        snapshot = self._members.snapshot(agent_id)
        for stored in snapshot:
            package = package_name(stored.get("namespace", ""), stored.get("name", ""))
            member = qualified_member(package, stored["member"])
            local = local_member(package, member)
            version = stored.get("version") or ""
            ref = {"package": package, "version": version, "member": local}
            state = self._members.state(ref) if version else None
            try:
                definition = self._members.member(ref)
            except CoreError:
                definition = None
            problem = self._members.problem(ref) if version else MISSING_VERSION
            axes = stored.get("axes") or {}
            bind = bool(axes.get("bind"))
            items.append(
                {
                    "ref": {**ref, "member": member},
                    "description": (
                        definition.get("description", "")
                        if definition is not None
                        else str(stored.get("data", {}).get("description", ""))
                    ),
                    "kind": stored["type"],
                    "visible": bool(axes.get("visible", True)),
                    "bind": bind,
                    "allowed": is_member_granted(stored),
                    "admin_denied": _denied(stored),
                    "bindable": bool(state and state.get("bindable")),
                    "grantable": bool(state and state.get("grantable")),
                    "available": bool(
                        definition is not None
                        and problem is None
                        and self._members.template_candidate(ref)
                    ),
                    "problem": problem,
                    "bindings": stored["bindings"],
                    "versions": list(stored.get("versions", [])),
                }
            )
        return _outcome(
            {
                "items": items,
                "next_cursor": None,
                "revision": self._members.revision(agent_id, snapshot),
            }
        )

    def update_members(
        self, agent_id: str, members: list[Any], expected_revision: str, preview: bool = False
    ) -> ActionOutcome:
        """比较读取时修订与提交时修订，拒绝旧表覆盖。"""
        identifier(agent_id, "Agent 标识")
        if not isinstance(members, list) or len(members) > MAX_MEMBERS:
            raise CoreError("INVALID_ARGUMENT", "实例成员列表无效")
        if type(preview) is not bool or not isinstance(expected_revision, str):
            raise CoreError("INVALID_ARGUMENT", "成员修订或预览标记无效")
        snapshot = self._members.snapshot(agent_id)
        self._members.revision(agent_id, snapshot, expected_revision)
        return self._save(agent_id, members, snapshot, expected_revision, preview=preview)

    def _save(
        self,
        agent_id: str,
        members: list[Any],
        snapshot: list[dict],
        revision: str,
        *,
        preview: bool = False,
    ) -> ActionOutcome:
        previous = {_identity(row): row for row in snapshot}
        pending: dict[ToolRef, dict[str, Any]] = {}
        desired: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()
        selected: dict[tuple[str, str], set[str]] = {}
        for item in members:
            if (
                not isinstance(item, dict)
                or item.keys() - {"allowed"} != {"ref", "visible", "bind"}
                or type(item["visible"]) is not bool
                or type(item["bind"]) is not bool
                or ("allowed" in item and type(item["allowed"]) is not bool)
            ):
                raise CoreError("INVALID_ARGUMENT", "实例成员项无效")
            requested = _ref(item["ref"])
            package = requested["package"]
            ref = {
                "package": package,
                "version": requested["version"],
                "member": local_member(package, requested["member"]),
            }
            visible, bind = item["visible"], item["bind"]
            allowed = item.get("allowed", bind)
            if bind and not allowed:
                raise CoreError("INVALID_ARGUMENT", "绑定成员须同时授权")
            if allowed and not visible:
                raise CoreError("INVALID_ARGUMENT", "已绑定成员必须可见")
            member = qualified_member(package, requested["member"])
            key = (package, member, ref["version"])
            versions = selected.setdefault((package, member), set())
            if key in seen or (
                versions
                and (
                    key not in previous
                    or any((package, member, v) not in previous for v in versions)
                )
            ):
                raise CoreError("INVALID_ARGUMENT", "同一成员只能选择一个版本")
            versions.add(ref["version"])
            seen.add(key)
            old = previous.get(key)
            if old is not None and allowed and _denied(old):
                raise CoreError("ABILITY_DENIED", "该版本已由管理员撤销，请由管理员重新授权")
            if old is None:
                if self._members.template_candidate(ref) is None:
                    raise CoreError("ABILITY_UNAVAILABLE", "指定能力成员版本当前不可用")
                definition = self._members.member(ref)
                entry = {name: definition[name] for name in MEMBER_KEYS}
                entry["version"] = ref["version"]
                entry["data"] = dict(entry["data"])
                mcp = entry["data"].pop("mcp", None)
                if mcp is not None:
                    entry["type"] = "mcp"
                    entry["data"].update(server=mcp["server"], tool=mcp["tool"])
                    if mcp.get("read_only"):
                        entry["data"]["read_only"] = True
            else:
                entry = {name: old[name] for name in MEMBER_KEYS}
            axes: dict[str, Any] = dict(old.get("axes") or {}) if old else {}
            if allowed and not bind and entry["type"] != "skill":
                raise CoreError("INVALID_ARGUMENT", "只有 Skill 可以按需读取")
            was_allowed = old is not None and is_member_granted(old)
            if old is not None and allowed and (not was_allowed or (bind and not axes.get("bind"))):
                if self._members.template_candidate(ref) is None:
                    raise CoreError("ABILITY_UNAVAILABLE", "该版本当前不可授予")
            if bind and not was_allowed and entry["type"] != "skill":
                pending[ToolRef(**ref)] = axes
            if allowed and not bind:
                axes["on_demand"] = True
            else:
                axes.pop("on_demand", None)
            if not bind:
                axes.pop("tools", None)
                if was_allowed and not allowed:
                    axes.pop("grant_source", None)
            axes.update(visible=visible, bind=bind)
            entry["axes"] = axes
            desired.append(entry)
        if any(_denied(row) and key not in seen for key, row in previous.items()):
            raise CoreError("ABILITY_DENIED", "请保留管理员已拒绝的成员及其版本")
        desired.sort(
            key=lambda item: (item["namespace"], item["name"], item["version"], item["member"])
        )
        reserved = {name for item in desired for name in item["axes"].get("tools", {})}
        aliases = derived_aliases(
            list(pending), reserved=reserved, completion=self._members.permits_turn_completion
        )
        for reference, name in aliases.items():
            pending[reference]["tools"] = {name: {"id": uuid4().hex, "default": True}}
        if preview:
            # 与提交共用同一份校验和名称分配。预览不签发绑定标识。
            return _outcome(
                {
                    "changed": False,
                    "preview": [
                        {
                            "ref": {
                                "package": _identity(row)[0],
                                "member": row["member"],
                                "version": row["version"],
                            },
                            "bindings": sorted(row["axes"].get("tools", {})),
                        }
                        for row in desired
                    ],
                }
            )
        bound = []
        for item in desired:
            if not is_member_granted(item):
                continue
            package = package_name(item["namespace"], item["name"])
            bound.append(
                {
                    "package": package,
                    "version": item["version"],
                    "member": local_member(package, item["member"]),
                }
            )
        changed = self._members.replace(agent_id, desired, bound, revision)
        return _outcome({"changed": changed}, changed)

    def set_member_bound(
        self, *, agent_id: str, ref: dict, bind: bool, expected_revision: str | None = None
    ) -> ActionOutcome:
        """只更改调用方指定的精确成员，不把旧版请求转投同名版本。"""
        identifier(agent_id, "Agent 标识")
        requested = ToolRef(**_ref(ref))
        package = requested.package
        member = qualified_member(package, requested.member)
        key = (package, member, requested.version)
        snapshot = self._members.snapshot(agent_id)
        revision = self._members.revision(agent_id, snapshot, expected_revision)
        keys = {_identity(entry) for entry in snapshot}
        if key not in keys:
            if any(k[:2] == key[:2] for k in keys):
                raise CoreError(
                    "ABILITY_VERSION_MISMATCH", "请求版本与实例当前成员不符，请刷新后核对"
                )
            if not bind:
                return _outcome({"allowed": False, "changed": False})
        members = []
        for entry in snapshot:
            pkg, full, version = _identity(entry)
            axes = entry.get("axes") or {}
            members.append(
                {
                    "ref": {"package": pkg, "member": full, "version": version},
                    "visible": bool(axes.get("visible", True)),
                    "bind": bind if (pkg, full, version) == key else bool(axes.get("bind")),
                    "allowed": bind if (pkg, full, version) == key else is_member_granted(entry),
                }
            )
        if key not in keys:
            if len(members) >= MAX_MEMBERS:
                raise CoreError("INVALID_ARGUMENT", "实例成员数量超限")
            members.append(
                {"ref": {**asdict(requested), "member": member}, "visible": True, "bind": True}
            )
        return self._save(agent_id, members, snapshot, revision)
