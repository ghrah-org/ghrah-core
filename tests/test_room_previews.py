# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""预览地址必须同时绑定当前轮次、模型进程域和对话授权。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from ghrah.legacy.communication.records import RoomAddress
from ghrah.legacy.errors import CoreError
from ghrah.project_runtime.room_previews import RoomPreviews


async def test_observe_attempt() -> None:
    """观察者合并拉取，错域、过期尝试和权限变化均不得沿用旧正文。"""
    room = RoomAddress("project", "room")
    target = dict(
        agent_id="agent",
        branch_id="branch",
        delivery_id="delivery",
        instance_id="instance",
        turn_id="turn",
        generation=1,
        after="",
    )
    claim = SimpleNamespace(
        run=SimpleNamespace(agent_id="agent", instance_id="instance"),
        turn=SimpleNamespace(
            message=SimpleNamespace(room=room),
            turn_id="turn",
            delivery=SimpleNamespace(
                delivery_id="delivery", branch_id="branch", execution_generation=1
            ),
        ),
        tool_policy=None,
    )
    core = Mock()
    model = SimpleNamespace(supports_conversation=True)
    core.abilities.allows_conversation.return_value = False
    caller = SimpleNamespace(
        open_receipt=AsyncMock(return_value={"handle_id": "preview", "domain_id": "other"}),
        call=AsyncMock(return_value={"seq": 1, "text": "首段", "truncated": False}),
        close=AsyncMock(),
    )
    previews = RoomPreviews(core)

    def lease(call_id: str):
        return previews.lease(claim, model, caller, "/model", "domain", call_id)

    with lease("denied") as token:
        assert token is None
    core.abilities.allows_conversation.return_value = True
    with lease("moved"):
        assert not previews.read(room, target)["revision"]
        async with asyncio.timeout(1):
            while not caller.close.await_count:
                await asyncio.sleep(0)
        caller.call.assert_not_awaited()
    caller.open_receipt.return_value["domain_id"] = "domain"
    with lease("first") as token:
        assert not previews.read(RoomAddress("project", "other"), target)["revision"]
        assert not previews.read(room, {**target, "generation": 2})["revision"]
        async with asyncio.timeout(1):
            while not (snapshot := previews.read(room, target))["revision"]:
                await asyncio.sleep(0)
        caller.call.assert_awaited_once_with(
            "preview", "step", {"read_preview": token, "call_id": "first", "after": 0}
        )
        assert snapshot["text"] == "首段"
        assert previews.read(room, {**target, "after": snapshot["revision"]})["text"] is None
        core.abilities.allows_conversation.return_value = False
        assert not previews.read(room, target)["revision"]
    core.abilities.allows_conversation.return_value = True
    with lease("retry") as retry:
        assert retry and retry != token
        assert not previews.read(room, target)["revision"]
        core.messages.require_model_attempt.side_effect = CoreError("STALE_DELIVERY", "已结束")
        assert not previews.read(room, target)["revision"]
    assert not previews.read(room, target)["revision"]
    await asyncio.sleep(0)
