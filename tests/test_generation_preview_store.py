"""验证 Core 内存流式预览表与 ProjectAgentModelDTO/RoomService 的向后兼容投影。"""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from ghrah.entity import ActionOutcome, CallContext
from ghrah.entity.project_agent import ProjectAgentModelDTO
from ghrah.routing.facades.project_agent import ProjectAgentFacade
from ghrah.service.messages.generation_preview import (
    MAX_PREVIEW_REASONING_BYTES,
    MAX_PREVIEW_TEXT_BYTES,
    GenerationPreviewStore,
)


def test_generation_preview_store_monotonic_bounds_and_done_cleanup() -> None:
    store = GenerationPreviewStore()
    base = {
        "turn_id": "t" * 32,
        "delivery_id": "d" * 32,
        "call_id": "c" * 32,
        "generation": 1,
    }
    assert store.update("agent-1", {**base, "seq": 1, "text": "你好", "reasoning": "先分析"})
    assert store.get("agent-1", base["turn_id"], base["delivery_id"], 1) == {
        "seq": 1,
        "text": "你好",
        "reasoning": "先分析",
        "tool_names": [],
    }
    # 同 call_id 乱序旧帧会被丢弃
    assert not store.update("agent-1", {**base, "seq": 0, "text": "旧文本"})
    assert store.get("agent-1", base["turn_id"], base["delivery_id"], 1)["text"] == "你好"

    # 新一轮迭代（新 call_id）可重置 seq 并覆盖预览
    call2 = {**base, "call_id": "e" * 32}
    assert store.update(
        "agent-1",
        {
            **call2,
            "seq": 0,
            "text": "x" * (MAX_PREVIEW_TEXT_BYTES + 200),
            "reasoning": "r" * (MAX_PREVIEW_REASONING_BYTES + 100),
            "tool_names": ["read_file", "  ", "edit_file"],
        },
    )
    snap = store.get("agent-1", base["turn_id"], base["delivery_id"], 1)
    assert snap is not None
    assert len(snap["text"].encode("utf-8")) <= MAX_PREVIEW_TEXT_BYTES
    assert len(snap["reasoning"].encode("utf-8")) <= MAX_PREVIEW_REASONING_BYTES
    assert snap["tool_names"] == ["read_file", "edit_file"]

    # 旧 call_id 迟到的 done=True 不得清理新 call_id 的预览
    assert store.update("agent-1", {**base, "seq": 2, "done": True})
    assert store.get("agent-1", base["turn_id"], base["delivery_id"], 1) is not None

    # 当前 call_id 的 done=True 立即清理
    assert store.update("agent-1", {**call2, "seq": 1, "done": True})
    assert store.get("agent-1", base["turn_id"], base["delivery_id"], 1) is None


@pytest.mark.asyncio
async def test_project_agent_model_facade_routes_preview_without_breaking_model_query() -> None:
    store = GenerationPreviewStore()
    queries = Mock()
    queries.model.return_value = ActionOutcome(
        {"config_revision": 2, "model_endpoint": "ep-1"},
        "NO_EFFECT",
    )
    facade = ProjectAgentFacade(
        manager=Mock(),
        queries=queries,
        abilities=Mock(),
        require_owner=lambda _agent_id: None,
        previews=store,
    )
    ctx = CallContext.for_test()

    # 普通查询仍直达 queries.model
    query_res = await facade.project_agent_model(ctx, ProjectAgentModelDTO(agent_id="a1"))
    assert query_res.value.as_wire() == {"config_revision": 2, "model_endpoint": "ep-1"}
    queries.model.assert_called_once_with(agent_id="a1")

    # 携带 preview 时写入内存预览表且不触碰 queries.model
    preview_res = await facade.project_agent_model(
        ctx,
        ProjectAgentModelDTO(
            agent_id="a1",
            preview={
                "turn_id": "t1",
                "delivery_id": "d1",
                "call_id": "c1",
                "generation": 1,
                "seq": 1,
                "text": "流式输出",
            },
        ),
    )
    assert preview_res.value.as_wire()["accepted"] is True
    assert store.get("a1", "t1", "d1", 1)["text"] == "流式输出"
    assert queries.model.call_count == 1
