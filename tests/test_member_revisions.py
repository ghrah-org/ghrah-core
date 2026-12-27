"""实例授权在旧窗口、精确撤权、混合版本及进程重开时的业务回归。"""

from contextlib import closing
from dataclasses import asdict

import pytest
from ghrah.ability_management.ability_api import AbilityApi
from ghrah.builtin_abilities import core_tools
from ghrah.legacy.ability.package.library import AbilityLibrary
from ghrah.legacy.ability.records import ToolRef
from ghrah.legacy.agents.service.management import AgentManagement
from ghrah.legacy.core import open_core
from ghrah.legacy.errors import CoreError
from ghrah.project_runtime.agent_manager import AgentManager

OLD = ToolRef("ghrah.core", "0.1.0", "branch_info")
NEW = ToolRef("ghrah.core", "0.6.0", "branch_info")
CHAT = ToolRef("ghrah.core", "0.6.0", "conversation")


def _create(core, library):
    agent = AgentManagement(core, library).create(
        "host",
        name="测试",
        request_id="create",
        abilities=[dict(asdict(r), kind="operation") for r in (NEW, CHAT)],
    )[0]["agent_id"]
    api = AbilityApi(core, library)
    return agent, api, AgentManager(core, api, None).handlers()


def _draft(api, agent):
    result = api.list_instance_members(agent_id=agent).value
    return dict(
        agent_id=agent,
        expected_revision=result["revision"],
        members=[{k: item[k] for k in ("ref", "visible", "bind")} for item in result["items"]],
    )


def test_old_version_cannot_revoke_current(tmp_path):
    with (
        open_core(tmp_path / "core.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        agent, api, handlers = _create(core, library)
        before = core.abilities.instance_member_snapshot(agent)
        with pytest.raises(CoreError) as error:
            handlers["project_agent_ability_revoke"](
                agent_id=agent,
                ref=asdict(OLD),
                expected_revision=_draft(api, agent)["expected_revision"],
            )
        assert error.value.code == "ABILITY_VERSION_MISMATCH"
        with pytest.raises(CoreError) as admin:
            api.revoke(
                agent_id=agent,
                ref=asdict(OLD),
                expected_revision=_draft(api, agent)["expected_revision"],
            )
        assert admin.value.code == "ABILITY_VERSION_MISMATCH"
        assert before == core.abilities.instance_member_snapshot(agent)


def test_null_revision_is_not_an_internal_call(tmp_path):
    with (
        open_core(tmp_path / "core.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        agent, api, handlers = _create(core, library)
        before = _draft(api, agent)
        for action in ("grant", "revoke"):
            args = dict(agent_id=agent, ref=asdict(NEW), expected_revision=None)
            with pytest.raises(CoreError) as project:
                handlers[f"project_agent_ability_{action}"](**args)
            assert project.value.code == "INVALID_ARGUMENT"
            with pytest.raises(CoreError) as admin:
                api.invoke(f"ability_{action}", args)
            assert admin.value.code == "INVALID_ARGUMENT"
        assert before == _draft(api, agent)


def test_two_windows_cannot_restore_revoked_member(tmp_path):
    database = tmp_path / "core.db"
    with open_core(database) as core, closing(AbilityLibrary(core, None, core_tools)) as library:
        agent, api, handlers = _create(core, library)
        first, second = _draft(api, agent), _draft(api, agent)
        first["members"] = [
            row for row in first["members"] if row["ref"]["member"].endswith("conversation")
        ]
        second["members"] = [
            row for row in second["members"] if row["ref"]["member"].endswith("branch_info")
        ]
        handlers["project_agent_ability_update_members"](**first)
        with pytest.raises(CoreError) as error:
            api.update_members(**second)
        assert error.value.code == "REVISION_CONFLICT"
        state = _draft(api, agent)
        assert state["members"] == first["members"]
    with open_core(database) as core, closing(AbilityLibrary(core, None, core_tools)) as library:
        assert _draft(AbilityApi(core, library), agent) == state
        assert core.abilities.granted_members(agent) == (CHAT,)


def test_admin_denial_survives_project_save_and_stale_requests(tmp_path):
    with (
        open_core(tmp_path / "core.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        agent, api, handlers = _create(core, library)
        stale = _draft(api, agent)
        core.abilities.revoke(agent, NEW)
        with pytest.raises(CoreError) as error:
            handlers["project_agent_ability_update_members"](**stale)
        assert error.value.code == "REVISION_CONFLICT"
        current = _draft(api, agent)
        assert not api.update_members(**current).value["changed"]
        with pytest.raises(CoreError) as denied:
            handlers["project_agent_ability_grant"](
                agent_id=agent, ref=asdict(NEW), expected_revision=current["expected_revision"]
            )
        assert denied.value.code == "ABILITY_DENIED"
        core.abilities.apply_template_grants(agent, [NEW, CHAT])
        assert core.abilities.explain(agent, NEW).source == "admin"
        assert not core.abilities.explain(agent, NEW).allowed


def test_mixed_versions_only_revoke_the_requested_one(tmp_path):
    with (
        open_core(tmp_path / "c.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        agent, api, handlers = _create(core, library)
        core.abilities.grant(agent, OLD)
        alias = core.abilities.bind(agent, "explicit", NEW)
        draft = _draft(api, agent)
        handlers["project_agent_ability_revoke"](
            agent_id=agent, ref=asdict(OLD), expected_revision=draft["expected_revision"]
        )
        assert not core.abilities.explain(agent, OLD).allowed
        assert core.abilities.explain(agent, NEW).allowed
        assert core.abilities.bind(agent, "explicit", NEW).binding_id == alias.binding_id
        assert len(_draft(api, agent)["members"]) == 3


def test_compare_again_inside_writer_prevents_racing_a_binding(tmp_path, monkeypatch):
    with (
        open_core(tmp_path / "c.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        agent, api, _ = _create(core, library)
        draft = _draft(api, agent)
        original = core.abilities.replace_instance_members

        def concurrent(*args, **kwargs):
            core.abilities.bind(agent, "late", NEW)
            return original(*args, **kwargs)

        monkeypatch.setattr(core.abilities, "replace_instance_members", concurrent)
        with pytest.raises(CoreError) as error:
            api.update_members(**draft)
        assert error.value.code == "REVISION_CONFLICT"
        assert "late" in core.abilities.bindings(agent, NEW)


def test_preview_has_no_effect_and_switch_uses_new_ids(tmp_path):
    db = tmp_path / "switch.db"
    with open_core(db) as core, closing(AbilityLibrary(core, None, core_tools)) as library:
        agent, api, handlers = _create(core, library)
        initial = core.abilities.binding_snapshot(agent)["bindings"][0]
        core.abilities.bind(agent, "custom", NEW)
        before = core.abilities.instance_member_snapshot(agent)
        draft = _draft(api, agent)
        for item in draft["members"]:
            if item["ref"]["member"].endswith(".branch_info"):
                item["ref"]["version"] = OLD.version
        draft["members"].append(
            {
                "ref": asdict(ToolRef("ghrah.core", "0.6.0", "read_payload")),
                "visible": True,
                "bind": False,
            }
        )
        save = handlers["project_agent_ability_update_members"]
        result = save(**draft, preview=True)
        assert result.reported_effect == "NO_EFFECT" and not result.value["changed"]
        assert sorted(n for row in result.value["preview"] for n in row["bindings"]) == [
            "branch_info"
        ]
        assert core.abilities.instance_member_snapshot(agent) == before
        assert save(**draft).value["changed"]
        active = core.abilities.binding_snapshot(agent)["bindings"][0]
        assert active["binding_id"] != initial["binding_id"] and active["ref"] == asdict(OLD)
        assert set(core.abilities.granted_members(agent)) == {OLD, CHAT}
        final = _draft(api, agent)
        assert final["expected_revision"] != draft["expected_revision"]
    with open_core(db) as core, closing(AbilityLibrary(core, None, core_tools)) as library:
        assert _draft(AbilityApi(core, library), agent) == final
        assert core.abilities.binding_snapshot(agent)["bindings"] == [active]


def test_management_and_project_use_same_revision_and_keep_admin_denial(tmp_path):
    with (
        open_core(tmp_path / "c.db") as core,
        closing(AbilityLibrary(core, None, core_tools)) as library,
    ):
        agent, api, _ = _create(core, library)
        initial = _draft(api, agent)
        assert (
            api.inspect(agent_id=agent, ref=asdict(NEW)).value["revision"]
            == initial["expected_revision"]
        )
        api.revoke(agent_id=agent, ref=asdict(NEW), expected_revision=initial["expected_revision"])
        with pytest.raises(CoreError) as conflict:
            api.grant(
                agent_id=agent, ref=asdict(NEW), expected_revision=initial["expected_revision"]
            )
        assert conflict.value.code == "REVISION_CONFLICT"
        current = _draft(api, agent)
        with pytest.raises(CoreError) as omission:
            api.update_members(**{**current, "members": []})
        assert omission.value.code == "ABILITY_DENIED"
        assert current == _draft(api, agent)
        api.grant(agent_id=agent, ref=asdict(NEW), expected_revision=current["expected_revision"])
        assert core.abilities.explain(agent, NEW).allowed
