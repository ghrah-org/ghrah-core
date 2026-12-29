# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""工作目录附件只变更本次模型请求，并与普通 Room 和原生图片共存。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from ghrah.legacy.ability.records import BoundTool, ToolRef, ToolSpec
from ghrah.legacy.agents.service.model_tool_wire import input_wire
from ghrah.legacy.chat.actor import Message
from ghrah.legacy.chat.content import ContentBlock
from ghrah.legacy.errors import CoreError
from ghrah.project_runtime.project_model import ProjectTextModel
from ghrah.project_runtime.room_model_assets import RoomModelAssets

FILE, IMAGE = "a" * 32, "b" * 32
PATH = f"attachments/{FILE}/记录.txt"


def _claim():
    return SimpleNamespace(turn=SimpleNamespace(delivery=SimpleNamespace(delivery_id="delivery")))


@pytest.mark.parametrize("native", [True, False])
async def test_mixed_blocks(native: bool) -> None:
    """非视觉模型只需文本，视觉模型保留原生图片块，工具提示沿用实际别名。"""
    message = Message(
        "user",
        "整理",
        (ContentBlock("text", "整理"), ContentBlock("file", FILE), ContentBlock("image", IMAGE)),
        ("project", "room"),
    )
    request = {"messages": [input_wire(message)]}
    assets = RoomModelAssets(Mock(), Mock())
    assets._read = AsyncMock(
        side_effect=[
            {"attachment_id": FILE, "workspace_path": PATH},
            {"attachment_id": IMAGE, "workspace_path": f"attachments/{IMAGE}/图片.png"},
        ]
    )
    with assets.lease(_claim(), "worker", (message,)) as token:
        assert (
            await assets.prefer_workspace(
                "worker", token, request, {"read_file": "read_page"}, native_images=native
            )
            is native
        )
        assets._read.assert_any_await(
            "worker", token, FILE, metadata_only=True, model_delivery_id="delivery"
        )
    (projected,) = request["messages"]
    assert PATH in projected["text"] and "read_page" in projected["text"]
    assert "write_file" not in projected["text"] and "search_skills" not in projected["text"]
    assert message.blocks[1] == ContentBlock("file", FILE)
    if native:
        assert projected["blocks"][-1] == {"type": "image", "attachment_id": IMAGE}
        assert assets._read.await_count == 1
    else:
        assert "blocks" not in projected and "图片.png" in projected["text"]


@pytest.mark.parametrize("path", [None, "/home/private", "../a", "C:\\file", ""])
async def test_missing_or_invalid_path(path: str | None) -> None:
    """旧版、没有副本或路径越界时保留原始块与租约。"""
    message = Message("user", "", (ContentBlock("file", FILE),), ("project", "room"))
    request = {"messages": [input_wire(message)]}
    assets = RoomModelAssets(Mock(), Mock())
    assets._read = AsyncMock(return_value={"attachment_id": FILE, "workspace_path": path})
    if path is None:
        assets._read.side_effect = CoreError("INVALID_ARGUMENT", "旧版")
    with assets.lease(_claim(), "worker", (message,)) as token:
        assert await assets.prefer_workspace(
            "worker", token, request, {"read_file": "read_file"}, native_images=False
        )
    assert request["messages"] == [input_wire(message)]


def test_shell_guidance_is_scoped_to_exact_tool() -> None:
    """命令建议跟随成员身份，不修改原定义或同名工具。"""
    model = ProjectTextModel(None, "/model", "domain", Mock(), None, None)
    spec = ToolSpec("execute_command", "执行")
    tools = tuple(
        BoundTool(name, name, ToolRef(package, "0.1.0", spec.member), spec)
        for name, package in (("shell_alias", "ghrah.shell"), ("execute_command", "other"))
    )
    shell, other = model._request((), tools, "request")["tools"]
    assert "bytes_written" in shell["description"]
    assert other["description"] == spec.description == "执行"
