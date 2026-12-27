"""内建 Core 从默认候选、实例创建到受管工具和文本结算的业务回归。"""

import json
import shutil
import sqlite3
from contextlib import closing
from dataclasses import asdict

import pytest
from ghrah.ability_management.ability_api import AbilityApi
from ghrah.builtin_abilities import core_tools
from ghrah.builtin_abilities.core_host import CORE_PRINCIPAL, CoreHost
from ghrah.legacy.ability.execution.trust import ExecutablePin, ScriptPin
from ghrah.legacy.ability.package import sources
from ghrah.legacy.ability.package.library import AbilityLibrary
from ghrah.legacy.ability.records import ToolRef
from ghrah.legacy.agents.entity.turn_state import ToolCall, ToolResult
from ghrah.legacy.agents.service.management import AgentManagement
from ghrah.legacy.agents.service.turn_signal import TurnSignal
from ghrah.legacy.communication.submission import Submission
from ghrah.legacy.core import open_core
from ghrah.legacy.errors import CoreError
from ghrah.legacy.persistence.payload_files import PayloadFiles
from test_execution_sources import SKILL
from test_execution_sources import installed as installed
from test_managed_discovery import REF, SECOND_REF, EchoHost, _declare, _reply

VERSION = "0.6.0"
QUERIES = {"branch_info", "read_payload", "search_tools", "describe_tool"}
ACTIONS = {"execute_tool", "bind_member", "unbind_member", "end_task"}
TOOLS = QUERIES | ACTIONS
MEMBERS = TOOLS | {"conversation"}


def _ref(member):
    return ToolRef("ghrah.core", VERSION, member)


def _choices(core, library):
    """与 Agent 模板一样，从分页目录中选择版本最大的可选内建 Core。"""
    api = AbilityApi(core, library)
    group = next(
        row for row in api.catalog_groups().value["groups"] if row["full_name"] == "ghrah.core"
    )
    versions = [row["version"] for row in group["versions"] if not row["problem"]]
    candidates = {}
    cursor = None
    while True:
        page = api.catalog_list(cursor=cursor).value
        for row in page["items"]:
            if row["package"] == "ghrah.core" and row["version"] in versions:
                ref = ToolRef(row["package"], row["version"], row["member"])
                candidates.setdefault(ref.version, []).append(ref)
        cursor = page["next_cursor"]
        if cursor is None:
            break
    return candidates[next(v for v in reversed(versions) if v in candidates)]


def _create(core, library, refs):
    selected = [{**asdict(ref), "kind": "operation"} for ref in refs]
    receipt, created = AgentManagement(core, library).create(
        "subject", request_id="new", name="助手", abilities=selected
    )
    assert created
    agent = receipt["agent_id"]
    assert set(core.abilities.granted_members(agent)) == set(refs)
    run = core.agents.attach_run(agent, "worker")
    core.messages.accept_external(
        "viewer", core.messages.default_target(agent), Submission("q", "开始")
    )
    return run


class _TextModel:
    managed_tool_calls = supports_tool_calls = supports_conversation = True

    async def step_for_turn(self, inputs, tools, call_id):
        self.tools = {tool.name: tool.ref for tool in tools}
        assert len(self.tools) == len(tools)
        return "已完成"


@pytest.mark.parametrize("skill", [False, True])
async def test_default_core_can_deliver_text_without_supplemental_grants(tmp_path, skill):
    """默认选版能独立结算，选择技能工具也不应要求给旧 Core 补权限。"""
    with (
        open_core(tmp_path / "core.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        selected = _choices(core, library)
        extra = (
            [
                ToolRef("ghrah.skill", "0.1.0", name)
                for name in ("search_skills", "load_skill", "run_script")
            ]
            if skill
            else []
        )
        run = _create(core, library, selected + extra)
        model = _TextModel()
        turn = await core.run_next(run, model)
        assert turn.delivery.error is None, (selected, turn.delivery.error)
        assert turn.reply.text == "已完成"
        assert set(selected) == {_ref(name) for name in MEMBERS}
        assert model.tools == {ref.member: ref for ref in [*(_ref(name) for name in TOOLS), *extra]}


async def test_conversation_only_has_no_model_tool(tmp_path):
    with (
        open_core(tmp_path / "core.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        [conversation] = [ref for ref in _choices(core, library) if ref.member == "conversation"]
        state = library.state(conversation)
        assert state.conversation and state.grantable and state.requirement == "conversation_model"
        assert not (state.has_tool_entry or state.bindable or state.declarable or state.executable)
        assert not core.abilities.registry.declares(conversation)
        run = _create(core, library, [conversation])
        with pytest.raises(CoreError, match="没有工具入口"):
            core.abilities.bind(run.agent_id, "say", conversation)
        model = _TextModel()
        assert (await core.run_next(run, model)).reply.text == "已完成"
        assert model.tools == {}


@pytest.fixture
def complete_definitions(tmp_path, monkeypatch):
    """只装载完整 Core 与独立 Skill 的定义，保留各版本共享的实现代码。"""
    root = tmp_path / "builtin"
    for directory in ("core_complete", "skill"):
        source = sources.BUILTIN_ROOT / directory / "ability.yaml"
        (root / directory).mkdir(parents=True)
        shutil.copyfile(source, root / directory / source.name)
    monkeypatch.setattr(sources, "BUILTIN_ROOT", root)


@pytest.fixture
def standalone(tmp_path, complete_definitions):
    with (
        open_core(tmp_path / "core.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        group = next(g for g in library.groups()["groups"] if g["full_name"] == "ghrah.core")
        assert [v["version"] for v in group["versions"]] == [VERSION]
        assert set(group["operations"]) == MEMBERS
        yield core, library


class _BatchModel(_TextModel):
    def __init__(self, *batches):
        self.batches = iter(batches)
        self.tools = []
        self.results = {}

    async def step_for_turn(self, inputs, tools, call_id):
        self.tools.append({tool.name: tool.ref for tool in tools})
        self.results.update({i.call_id: i.value for i in inputs if isinstance(i, ToolResult)})
        batch = next(self.batches, ())
        return _reply(call_id, *batch) if batch else "已完成"


async def test_standalone_core_queries_dispatch_and_bindings(standalone, tmp_path):
    core, library = standalone
    registry = core.abilities.registry
    route = registry.resolve(_ref("branch_info"))
    assert isinstance(route.host, CoreHost)
    assert set(route.host.describe().refs) == {_ref(name) for name in QUERIES} | {
        ToolRef("ghrah.skill", "0.1.0", name) for name in ("search_skills", "load_skill")
    }
    for name in MEMBERS:
        ref = _ref(name)
        if name in QUERIES:
            assert registry.resolve(ref) is route
        else:
            assert not registry.declares(ref)
    host = EchoHost()
    _declare(core, host)
    run = _create(core, library, _choices(core, library))
    for ref in (REF, SECOND_REF):
        core.abilities.grant(run.agent_id, ref)
    claim = core.claim_next(run, 1)
    branch = claim.turn.delivery.branch_id
    files = PayloadFiles(core.abilities._db, run.agent_id, branch)
    page = files.reference("折叠正文".encode())["file_ref"]
    binding = {"ref": asdict(REF), "name": "inspect"}
    model = _BatchModel(
        (
            ToolCall("info", "branch_info", {}),
            ToolCall("read", "read_payload", {"file_ref": page, "offset": 0, "limit": 100}),
            ToolCall("search", "search_tools", {"query": "echo", "limit": 1}),
            ToolCall("describe", "describe_tool", {"ref": asdict(REF)}),
            ToolCall("call", "execute_tool", {"ref": asdict(REF), "arguments": {"value": "一次"}}),
            ToolCall("bind", "bind_member", binding),
        ),
        (
            ToolCall("next", "search_tools", {"query": "echo", "cursor": asdict(REF)}),
            ToolCall("unbind", "unbind_member", binding),
            ToolCall("denied", "execute_tool", {"ref": asdict(_ref("end_task")), "arguments": {}}),
            ToolCall(
                "text", "execute_tool", {"ref": asdict(_ref("conversation")), "arguments": {}}
            ),
        ),
    )
    done = await core.run_claim(claim, model, TurnSignal())
    assert done.reply.text == "已完成"
    assert [tools.get("inspect") for tools in model.tools] == [None, REF, None]
    results = model.results
    assert results["info"]["agent"]["branch_id"] == branch
    assert results["read"]["text"] == "折叠正文"
    assert results["search"]["next_cursor"] == asdict(REF)
    assert [row["ref"] for row in results["next"]["items"]] == [asdict(SECOND_REF)]
    assert results["describe"]["input_schema"]["required"] == ["value"]
    assert results["call"] == {"value": "一次"}
    assert len(host.calls) == 1 and host.calls[0][0] == REF
    assert results["bind"] == results["unbind"] == {"name": "inspect", "changed": True}
    assert core.abilities.explain(run.agent_id, REF).allowed
    assert results["denied"] == results["text"] == {"error": "ABILITY_DENIED"}
    with closing(sqlite3.connect(tmp_path / "core.db")) as db:
        outer, target = db.execute(
            "SELECT tool_ref,target_ref FROM managed_tool_calls WHERE call_id = 'call'"
        ).fetchone()
    assert ToolRef(*json.loads(outer)) == _ref("execute_tool")
    assert ToolRef(*json.loads(target)) == REF


@pytest.mark.parametrize("pinned", [False, True])
async def test_independent_skill_tools_use_only_new_core_for_text(
    tmp_path, complete_definitions, installed, pinned
):
    root, digest = installed
    pin = ScriptPin(ExecutablePin(SKILL, digest), "render")
    scripts = frozenset({pin}) if pinned else frozenset()
    with (
        open_core(tmp_path / "core.db") as core,
        closing(AbilityLibrary(core, root, core_tools, scripts=scripts)) as library,
    ):
        search, load, script = (
            ToolRef("ghrah.skill", "0.1.0", m)
            for m in ("search_skills", "load_skill", "run_script")
        )
        registry = core.abilities.registry
        host = registry.resolve(search).host
        assert len(host.describe().refs) == 6 + int(pinned)
        assert registry.online(script) is pinned
        run = _create(core, library, [_ref("conversation"), search, load, script])
        assert not core.abilities.explain(run.agent_id, SKILL).allowed
        core.abilities.grant(run.agent_id, SKILL)
        ref = {"ref": asdict(SKILL)}
        model = _BatchModel(
            (
                ToolCall("find", "search_skills", {}),
                ToolCall("body", "load_skill", ref),
                ToolCall("asset", "load_skill", {**ref, "path": "assets/example.md"}),
                ToolCall(
                    "script",
                    "run_script",
                    {**ref, "script": "render", "arguments": {"value": "ok"}},
                ),
            )
        )
        assert (await core.run_next(run, model)).reply.text == "已完成"
        assert model.tools[0] == {r.member: r for r in (search, load, script)}
        [item] = model.results["find"]["items"]
        assert item["in_load_scope"] and item["scripts"] == (["render"] if pinned else [])
        assert "包内技能正文" in model.results["body"]["content"]
        assert model.results["asset"]["content"] == "assets"
        assert model.results["script"] == (
            {"result": "ok", "secret": False} if pinned else {"error": "TOOL_UNAVAILABLE"}
        )
        assert registry.withdraw(registry.admitted(CORE_PRINCIPAL))
        library.reload()
        assert not any(registry.online(r) for r in (search, load, script))


async def test_standalone_end_task_settles_without_conversation(standalone):
    core, library = standalone
    run = _create(core, library, [_ref("end_task"), _ref("bind_member"), _ref("branch_info")])
    model = _BatchModel(
        (
            ToolCall("finish", "end_task", {"summary": "任务结束"}),
            ToolCall("late", "bind_member", {"ref": asdict(_ref("branch_info")), "name": "late"}),
        )
    )
    model.supports_conversation = False
    assert (await core.run_next(run, model)).reply.text == "任务结束"
    assert len(model.tools) == 1
    assert "late" not in core.abilities.bindings(run.agent_id, _ref("branch_info"))
    assert await core.run_next(run, model) is None


async def test_withdrawal_removes_queries_but_not_text_permission(standalone):
    core, library = standalone
    registry = core.abilities.registry
    run = _create(core, library, [_ref("conversation")])
    assert registry.withdraw(registry.admitted(CORE_PRINCIPAL))
    library.reload()
    for name in QUERIES:
        assert not registry.online(_ref(name))
        assert not library.state(_ref(name)).available
    for name in ACTIONS:
        assert core.abilities.trusted_managed(_ref(name))
    assert (await core.run_next(run, _TextModel())).reply.text == "已完成"


async def test_query_success_does_not_grant_text_settlement(standalone):
    core, library = standalone
    run = _create(core, library, [_ref("branch_info")])
    model = _BatchModel((ToolCall("info", "branch_info", {}),))
    turn = await core.run_next(run, model)
    assert model.results["info"]["agent"]["branch_id"] == turn.delivery.branch_id
    assert turn.delivery.error == "CONVERSATION_UNAVAILABLE"
    assert turn.reply is None


@pytest.mark.parametrize("both_at_start", [False, True])
async def test_text_settlement_needs_an_original_grant_still_live(tmp_path, both_at_start):
    old = ToolRef("ghrah.core", "0.1.0", "conversation")
    current = _ref("conversation")
    with (
        open_core(tmp_path / "core.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        run = _create(core, library, [current, old] if both_at_start else [current])

        class Switch(_TextModel):
            async def step_for_turn(self, inputs, tools, call_id):
                assert not tools
                core.abilities.revoke(run.agent_id, current)
                if not both_at_start:
                    core.abilities.grant(run.agent_id, old)
                return "在途文本"

        turn = await core.run_next(run, Switch())
        if both_at_start:
            assert turn.reply.text == "在途文本"
        else:
            assert turn.delivery.error == "CONVERSATION_UNAVAILABLE"
            assert turn.reply is None
        assert set(core.abilities.granted_members(run.agent_id)) == {old}


async def test_existing_system_bindings_have_priority_until_recomputed(tmp_path):
    old = [
        ToolRef("ghrah.core", "0.2.0", name)
        for name in ("search_tools", "describe_tool", "execute_tool")
    ] + [ToolRef("ghrah.core", "0.4.0", name) for name in ("bind_member", "unbind_member")]
    with (
        open_core(tmp_path / "core.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        run = _create(core, library, [_ref("conversation"), *old])
        for ref in old:
            core.abilities.grant(run.agent_id, _ref(ref.member))
        model = _TextModel()
        assert (await core.run_next(run, model)).reply.text == "已完成"
        assert model.tools == {ref.member: ref for ref in old}
        for ref in old:
            core.abilities.revoke(run.agent_id, ref)
        core.messages.accept_external(
            "viewer", core.messages.default_target(run.agent_id), Submission("next", "继续")
        )
        assert (await core.run_next(run, model)).reply.text == "已完成"
        assert model.tools == {ref.member: _ref(ref.member) for ref in old}
