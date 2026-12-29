"""解析分支策略，并固定显式覆盖使用的受管工具别名。"""

from dataclasses import asdict, replace

from ghrah.legacy.ability.access import AbilityAccess
from ghrah.legacy.ability.binding_policy import name_conflict
from ghrah.legacy.ability.records import BoundTool, ToolRef, valid_model_tool_name
from ghrah.legacy.ability.requests import request_schema
from ghrah.legacy.ability.system_entries import (
    FORWARDERS,
    LOAD_SKILL,
    RUN_SCRIPT,
    SCRIPT_RUNNERS,
    SKILL_LOAD,
    SKILL_SEARCH,
    SYSTEM_ENTRIES,
    generic_target,
    system_binding,
)
from ghrah.legacy.agents.entity.branch_configuration import (
    BranchBinding,
    BranchConfiguration,
    BranchToolChoice,
)
from ghrah.legacy.agents.entity.branch_tools import BranchTool, ResolvedTools
from ghrah.legacy.agents.entity.turn_contracts import ToolEffect, ToolTarget
from ghrah.legacy.agents.service.ask import ASK
from ghrah.legacy.errors import CoreError


def _binding(tool: BoundTool) -> BranchBinding:
    return BranchBinding(name=tool.name, ref=tool.ref, binding_id=tool.binding_id)


def tool_effect(abilities: AbilityAccess, ref: ToolRef) -> ToolEffect:
    """读取 Core 对工具当前效果类别的核定。"""
    if ref in FORWARDERS or ref in SCRIPT_RUNNERS:
        return "dispatch"
    if ref == ASK:
        return "input"
    if abilities.component_tools.approval_kind(ref) is not None:
        return "approval"
    if abilities.trusted_managed_effect(ref):
        return "effect"
    return "read"


def _eligibility(
    abilities: AbilityAccess,
    config: BranchConfiguration,
    binding: BranchBinding,
    current: BoundTool | None,
) -> str | None:
    if config.tool_mode == "text_only":
        return "TEXT_ONLY_POLICY"
    if config.tool_mode == "override" and binding.ref not in config.abilities:
        return "ABILITY_NOT_SELECTED"
    if current is None:
        return "BINDING_UNAVAILABLE"
    if current.ref != binding.ref or binding.binding_id not in (None, current.binding_id):
        return "BINDING_MISMATCH"
    if not abilities.managed_declarable(binding.ref):
        return "TOOL_NOT_MANAGED"
    if not valid_model_tool_name(binding.name):
        return "INVALID_TOOL_NAME"
    return None


def resolve_branch_tools(
    abilities: AbilityAccess, agent_id: str, config: BranchConfiguration
) -> ResolvedTools:
    """从当前有效授权、分支策略和经核定的效果契约解析一次候选。"""
    current = {tool.name: tool for tool in abilities.authorized_tools(agent_id)}
    defaults = {tool.name for tool in abilities.authorized_tools(agent_id, defaults_only=True)}
    grants = abilities.granted_members(agent_id)
    mode = config.tool_mode
    entries = {}
    if mode != "text_only":
        # 同名入口并存时沿用先前的精确授权，单独迁移的成员才使用新入口。
        for ref in SYSTEM_ENTRIES:
            if ref.member in entries:
                continue
            if ref in grants and abilities.managed_declarable(ref):
                spec = abilities.catalog.tool_spec(ref)
                if spec is not None:
                    entries[ref.member] = system_binding(ref, spec)

    # 只为配套的系统入口补充指引。预算预检和模型请求共用同一份声明。
    search = entries.get(SKILL_SEARCH.member)
    load = entries.get(SKILL_LOAD.member)
    if (
        search
        and load
        and search.ref == SKILL_SEARCH
        and load.ref == SKILL_LOAD
        and any(abilities.skill_available(ref) for ref in grants)
    ):
        for tool, hint in (
            (
                search,
                "遇到可能有专门流程、格式或检查清单的任务，先主动用一个简短的主题词搜索技能，"
                "不必等用户点名。空格分隔的词须全部匹配。"
                "首次无结果时，留空 query 浏览一次再继续。闲聊无需搜索。"
                "选择相关且 in_load_scope 为 true 的结果，按返回的精确 ref 调用 load_skill。",
            ),
            (
                load,
                "先用 search_skills 返回的 ref 读取正文，再用同一 ref 和正文声明的相对 path "
                "按需读取参考资料。把规则用于实际任务并交付结果，不要只复述技能。"
                "不得越过用户授权。加载失败时不要声称已使用该技能。",
            ),
        ):
            entries[tool.name] = replace(
                tool, spec=replace(tool.spec, description=tool.spec.description + " " + hint)
            )

    chosen = (
        config.bindings
        if mode == "override"
        else tuple(
            _binding(tool)
            for name, tool in current.items()
            if mode == "text_only" or name in defaults
        )
    )
    source = "branch_override" if mode == "override" else "agent_default"
    rows = [BranchTool(_binding(tool), tool, None, "system") for tool in entries.values()]
    managed = list(entries.values())
    legacy = []
    selected_names = set()
    for binding in sorted(chosen, key=lambda item: item.name):
        tool = current.get(binding.name)
        if binding.name in entries and binding.ref == entries[binding.name].ref:
            selected_names.add(binding.name)
            continue
        reason = _eligibility(abilities, config, binding, tool)
        if binding.name in entries:
            reason = "SYSTEM_NAME_RESERVED"
        if reason is None:
            if abilities.registry.request_kind(tool.ref):
                tool = replace(
                    tool, spec=replace(tool.spec, parameters=request_schema(tool.spec.parameters))
                )
            managed.append(tool)
        if reason in (None, "TOOL_NOT_MANAGED", "INVALID_TOOL_NAME") and tool is not None:
            if abilities.executable(tool.ref):
                legacy.append(tool)
        rows.append(BranchTool(binding, tool if reason is None else None, reason, source))
        selected_names.add(binding.name)
    rows.extend(
        BranchTool(
            _binding(tool),
            None,
            "TOOL_NOT_SELECTED",
            "agent_default" if name in defaults else "branch_binding",
        )
        for name, tool in current.items()
        if name not in selected_names and name not in entries
    )
    reachable = []
    if any(tool.ref in FORWARDERS for tool in entries.values()):
        reachable.extend(
            ToolTarget(ref, tool_effect(abilities, ref))
            for ref in grants
            if generic_target(ref) and abilities.managed_declarable(ref)
        )
    if LOAD_SKILL.member in entries:
        reachable.extend(
            ToolTarget(ref, "skill") for ref in grants if abilities.skill_available(ref)
        )
    if RUN_SCRIPT.member in entries:
        reachable.extend(
            ToolTarget(ref, "script", script)
            for ref in grants
            for script in abilities.skill_scripts(ref, agent_id=agent_id)
        )
    return ResolvedTools(
        tuple(sorted(rows, key=lambda row: row.binding.name)),
        tuple(sorted(managed, key=lambda tool: tool.name)),
        tuple(legacy),
        tuple(ToolTarget(tool.ref, tool_effect(abilities, tool.ref)) for tool in managed),
        tuple(reachable),
    )


def _selectable_aliases(abilities: AbilityAccess, agent_id: str) -> dict[ToolRef, dict[str, str]]:
    aliases: dict[ToolRef, dict[str, str]] = {
        ref: {}
        for ref in abilities.granted_members(agent_id)
        if ref not in SYSTEM_ENTRIES and abilities.managed_declarable(ref)
    }
    for tool in abilities.authorized_tools(agent_id):
        if tool.ref in aliases and valid_model_tool_name(tool.name):
            aliases[tool.ref][tool.name] = tool.binding_id
    return aliases


def tool_candidates(abilities: AbilityAccess, agent_id: str) -> list[dict]:
    """列出获授权且可声明的成员，包含尚未绑定和离线的工具。"""
    return [
        {
            "ref": asdict(ref),
            "aliases": list(aliases),
            "binding_ids": aliases,
            "executor_registered": abilities.trusted_managed(ref),
        }
        for ref, aliases in _selectable_aliases(abilities, agent_id).items()
    ]


def select_branch_tools(
    abilities: AbilityAccess,
    agent_id: str,
    configuration: BranchConfiguration,
    choices: list[BranchToolChoice],
) -> tuple[BranchConfiguration, bool]:
    """在分支写事务内补齐绑定并更新本分支的可选工具集合。"""
    aliases = _selectable_aliases(abilities, agent_id)
    preferred: dict[ToolRef, str] = {}
    for item in configuration.bindings:
        if item.name in aliases.get(item.ref, ()):
            preferred.setdefault(item.ref, item.name)

    selected: dict[str, BranchBinding] = {}
    changed = False
    for choice in choices:
        ref = choice.ref
        if not abilities.explain(agent_id, ref).allowed:
            raise CoreError("ABILITY_DENIED", "Agent 尚未获授该能力成员")
        if ref not in aliases:
            raise CoreError("INVALID_TOOL_SELECTION", "该能力成员不能声明为受管工具")
        names = aliases[ref]
        default = ref.member if not names or ref.member in names else next(iter(names))
        name = choice.name if choice.name is not None else preferred.get(ref, default)
        previous = selected.get(name)
        if previous is not None:
            if previous.ref != ref:
                raise name_conflict(name, ref, previous.ref)
            raise CoreError("INVALID_TOOL_SELECTION", "分支工具名重复")
        bound = abilities.bind_in_transaction(
            agent_id, name, ref, managed=True, agent_default=False
        )
        if choice.binding_id is not None and choice.binding_id != bound.binding_id:
            raise CoreError("INVALID_TOOL_SELECTION", f"工具 {name} 的绑定标识已改变")
        changed |= name not in names
        selected[name] = _binding(bound)

    refs = dict.fromkeys(ref for ref in configuration.abilities if ref not in aliases)
    refs.update(dict.fromkeys(binding.ref for binding in selected.values()))
    config = configuration.model_copy(
        update={
            "abilities": tuple(refs),
            "bindings": tuple(selected.values()),
            "tool_mode": "override",
        }
    )
    return config, changed


def pin_branch_bindings(
    abilities: AbilityAccess,
    agent_id: str,
    before: BranchConfiguration,
    after: BranchConfiguration,
) -> BranchConfiguration:
    """在首次写入覆盖时为工具名补齐持久绑定标识。"""
    if after.tool_mode != "override":
        return after
    old = {(item.name, item.ref): item for item in before.bindings}
    current = {(tool.name, tool.ref): tool for tool in abilities.authorized_tools(agent_id)}
    bindings = []
    for binding in after.bindings:
        key = binding.name, binding.ref
        if binding.binding_id is None:
            if key in old and old[key].binding_id is not None:
                binding = old[key]
            elif key in current:
                binding = _binding(current[key])
        bindings.append(binding)
    return after.model_copy(update={"bindings": tuple(bindings)})


def validate_tool_selection(
    abilities: AbilityAccess,
    agent_id: str,
    before: BranchConfiguration,
    after: BranchConfiguration,
) -> None:
    """拒绝新增的无效工具选择，允许保留原有历史问题。"""
    if after.tool_mode != "override" or (
        before.tool_mode == after.tool_mode
        and (before.abilities, before.bindings) == (after.abilities, after.bindings)
    ):
        return
    previous = {
        (row.binding, row.reason) for row in resolve_branch_tools(abilities, agent_id, before).rows
    }
    for row in resolve_branch_tools(abilities, agent_id, after).rows:
        if (
            row.reason is not None
            and row.reason not in ("TOOL_NOT_SELECTED", "TOOL_NOT_MANAGED")
            and (row.binding, row.reason) not in previous
        ):
            raise CoreError("INVALID_TOOL_SELECTION", f"工具 {row.binding.name}：{row.reason}")


def require_selected_bindings(
    abilities: AbilityAccess, agent_id: str, config: BranchConfiguration
) -> None:
    """待采用的显式选择不能因撤权或换绑而悄悄缩小。"""
    if config.tool_mode != "override" or config.model_options.tools is False:
        return
    current = {_binding(tool) for tool in abilities.authorized_tools(agent_id)}
    if any(binding not in current for binding in config.bindings):
        raise CoreError("ABILITY_DENIED", "候选配置的工具绑定已失效")


def default_bindings(abilities: AbilityAccess, agent_id: str) -> tuple[BranchBinding, ...]:
    """读取当前默认绑定，供新迭代与节点保存的版本比较。"""
    return tuple(
        _binding(tool) for tool in abilities.authorized_tools(agent_id, defaults_only=True)
    )
