# SPDX-License-Identifier: Apache-2.0
"""按需读技能正文使用实例成员的独立授权，不能由可见性推断。"""

from contextlib import closing
from dataclasses import asdict

import pytest
from ghrah.ability_management.ability_api import AbilityApi
from ghrah.builtin_abilities import core_tools
from ghrah.legacy.ability.execution.trust import ExecutablePin, ScriptPin
from ghrah.legacy.ability.package.library import AbilityLibrary
from ghrah.legacy.ability.system_entries import SKILL_LOAD, SKILL_RUN, SKILL_SEARCH
from ghrah.legacy.agents.entity.directory import AgentTemplate
from ghrah.legacy.agents.entity.turn_state import ToolCall
from ghrah.legacy.agents.service.skill_catalog import bound_skills_message
from ghrah.legacy.agents.service.turn_signal import TurnSignal
from ghrah.legacy.core import open_core
from ghrah.legacy.errors import CoreError
from test_execution_sources import SKILL, Model, _claim
from test_execution_sources import installed as installed


def _save(api, agent, **options):
    page = api.list_instance_members(agent_id=agent).value
    rows = [
        {k: item[k] for k in ("ref", "visible", "bind", "allowed")}
        for item in page["items"]
        if item["kind"] != "skill"
    ]
    rows.append({"ref": asdict(SKILL), "visible": True, "bind": False, **options})
    api.update_members(agent_id=agent, members=rows, expected_revision=page["revision"])
    page = api.list_instance_members(agent_id=agent).value
    return next(row for row in page["items"] if row["kind"] == "skill")


@pytest.mark.parametrize("revoked", [False, True])
async def test_discovered_skill_and_revoke_during_turn(tmp_path, installed, revoked):
    """同一轮内撤权后，搜索不再列出，旧引用也不能读取正文或附件。"""
    with (
        open_core(tmp_path / "core.db", templates=(AgentTemplate("worker"),)) as core,
        closing(
            AbilityLibrary(
                core,
                installed[0],
                core_tools,
                scripts=frozenset({ScriptPin(ExecutablePin(SKILL, installed[1]), "render")}),
            )
        ) as library,
    ):
        agent, claim = _claim(core, (SKILL_LOAD, SKILL_RUN, SKILL_SEARCH))
        api = AbilityApi(core, library)
        assert not _save(api, agent)["allowed"]
        assert SKILL not in core.abilities.granted_members(agent)
        row = _save(api, agent, allowed=True)
        assert row["allowed"] and not row["bind"] and row["bindings"] == []
        assert bound_skills_message(core.abilities, agent) is None
        assert core.abilities.explain(agent, SKILL).allowed
        assert core.abilities.skill_scripts(SKILL) == ("render",)
        assert not core.abilities.skill_scripts(SKILL, agent_id=agent)

        def during():
            if revoked:
                assert core.abilities.revoke(agent, SKILL)

        def check(values):
            items = values["find"]["items"]
            assert values["terms"]["items"] == items
            assert not values["miss"]["items"]
            assert values["script"] == {"error": "ABILITY_DENIED"}
            if revoked:
                assert not items
                assert values["body"] == values["asset"] == {"error": "ABILITY_DENIED"}
            else:
                assert [i["ref"] for i in items] == [asdict(SKILL)]
                assert items[0]["in_load_scope"] and not items[0]["scripts"]
                assert "包内技能正文" in values["body"]["content"]
                assert values["asset"]["content"] == "assets"

        args = {"ref": asdict(SKILL)}
        calls = (
            ToolCall("find", "search_skills", {"query": "report-guide"}),
            ToolCall("terms", "search_skills", {"query": " 测试技能  REPORT-guide "}),
            ToolCall("miss", "search_skills", {"query": "测试技能 不相关"}),
            ToolCall("script", "run_script", {**args, "script": "render", "arguments": {}}),
            ToolCall("body", "load_skill", args),
            ToolCall("asset", "load_skill", {**args, "path": "assets/example.md"}),
        )
        result = await core.run_claim(claim, Model(calls, check, during), TurnSignal())
        assert result.reply.text == "完成"
        if revoked:
            with pytest.raises(CoreError, match="管理员"):
                _save(api, agent, allowed=True)
        else:
            assert _save(api, agent, bind=True)["allowed"]
            assert bound_skills_message(core.abilities, agent) is not None
            assert not _save(api, agent, allowed=False)["allowed"]
            assert bound_skills_message(core.abilities, agent) is None


def test_on_demand_requires_visible_skill(tmp_path, installed):
    """不可给普通操作或隐藏成员添加按需读取授权。"""
    with (
        open_core(tmp_path / "core.db", templates=(AgentTemplate("worker"),)) as core,
        closing(AbilityLibrary(core, installed[0], core_tools)) as library,
    ):
        agent, _ = _claim(core, ())
        api = AbilityApi(core, library)
        with pytest.raises(CoreError, match="只有 Skill"):
            _save(api, agent, ref=asdict(SKILL_LOAD), allowed=True)
        with pytest.raises(CoreError, match="可见"):
            _save(api, agent, visible=False, allowed=True)
        with pytest.raises(CoreError, match="同时授权"):
            _save(api, agent, bind=True, allowed=False)


def test_guidance_requires_both_entries_and_a_readable_skill(tmp_path, installed):
    """模型只在确实能找到并加载技能时收到使用提示，撤权后不保留。"""
    from ghrah.legacy.agents.entity.branch_configuration import BranchConfiguration
    from ghrah.legacy.agents.service.branch_tools import resolve_branch_tools

    with (
        open_core(tmp_path / "core.db", templates=(AgentTemplate("worker"),)) as core,
        closing(AbilityLibrary(core, installed[0], core_tools)) as library,
    ):
        agent, _ = _claim(core, (SKILL_SEARCH,))
        api = AbilityApi(core, library)
        config = BranchConfiguration(
            model_endpoint=None,
            system_prompt="",
            max_iterations=10,
            communication_timeout=30.0,
            abilities=(),
            bindings=(),
        )

        def descriptions():
            tools = resolve_branch_tools(core.abilities, agent, config).managed
            return {tool.name: tool.spec.description for tool in tools}

        _save(api, agent, allowed=True)
        assert "主动" not in descriptions()["search_skills"]
        core.abilities.grant(agent, SKILL_LOAD)
        assert "留空 query" in descriptions()["search_skills"]
        assert "in_load_scope" in descriptions()["search_skills"]
        assert "实际任务" in descriptions()["load_skill"]
        core.abilities.revoke(agent, SKILL)
        assert "主动" not in descriptions()["search_skills"]
