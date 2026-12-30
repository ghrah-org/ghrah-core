# SPDX-FileCopyrightText: 2026 chenxya <chenxya@ghrah.org>
# SPDX-License-Identifier: Apache-2.0
"""临时草稿只属于仍在执行的模型尝试，既不进入消息库也不改变详情版本。"""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from uuid import uuid4

from ghrah.legacy.agents.service.model_step import require_conversation
from ghrah.legacy.agents.service.ports import ToolModel
from ghrah.legacy.communication.records import DeliveryClaim, RoomAddress
from ghrah.legacy.core import Core
from ghrah.legacy.errors import CoreError
from ghrah_kernel.client import RemoteError
from ghrah_kernel.kernel_client import KernelClient

from .model_contract import ACTION
from .provider_calls import provider_reference


@dataclass(slots=True)
class _Attempt:
    claim: DeliveryClaim
    model: ToolModel
    caller: KernelClient
    path: str
    domain: str
    call_id: str
    token: str = field(default_factory=lambda: uuid4().hex)
    revision: str = ""
    seq: int = 0
    text: str | None = None
    truncated: bool = False
    thinking: dict[str, str] = field(default_factory=dict)
    pending: asyncio.Task[None] | None = None
    interested_until: float = 0

    async def observe(self) -> None:
        # Kernel 按打开对象串行执行。用同一会话另开只含 step 的句柄，核对原进程域。
        try:
            async with provider_reference(self.caller, self.path, ACTION) as receipt:
                if receipt["domain_id"] != self.domain:
                    self.revision, self.text = "", None
                    return
                while asyncio.get_running_loop().time() < self.interested_until:
                    await self.pull(receipt["handle_id"])
                    await asyncio.sleep(0.10)
        except RemoteError, OSError, TimeoutError:
            self.revision, self.text, self.seq = "", None, 0

    async def pull(self, handle: str) -> None:
        try:
            async with asyncio.timeout(0.8):
                result = await self.caller.call(
                    handle,
                    ACTION,
                    {"read_preview": self.token, "call_id": self.call_id, "after": self.seq},
                )
        except RemoteError, OSError, TimeoutError:
            self.revision, self.text, self.seq = "", None, 0
            return
        if not isinstance(result, dict):
            return
        seq, text, truncated = (result.get(k) for k in ("seq", "text", "truncated"))
        if (
            type(seq) is int
            and seq > self.seq
            and isinstance(text, str)
            and len(text.encode()) <= 8192
            and type(truncated) is bool
        ):
            self.thinking = {
                key: value
                for key in ("reasoning_content", "reasoning", "thinking_summary")
                if isinstance(value := result.get(key), str) and 0 < len(value.encode()) <= 8192
            }
            self.seq, self.text, self.truncated = seq, text, truncated
            self.revision = uuid4().hex


class RoomPreviews:
    """按需合并观察者的读取，单次尝试至多有一次拉取在途。"""

    def __init__(self, core: Core) -> None:
        self._core = core
        self._live: dict[str, _Attempt] = {}

    def _allowed(self, attempt: _Attempt) -> bool:
        try:
            self._core.messages.require_model_attempt(attempt.claim, attempt.call_id)
            require_conversation(self._core.abilities, attempt.claim, attempt.model)
        except CoreError:
            return False
        return True

    @contextmanager
    def lease(
        self,
        claim: DeliveryClaim,
        model: ToolModel,
        caller: KernelClient,
        path: str,
        domain: str,
        call_id: str,
    ) -> Iterator[str | None]:
        """绑定已核定的模型进程域，取消、失败、工具续跑均丢弃旧尝试。"""
        attempt = _Attempt(claim, model, caller, path, domain, call_id)
        if claim.turn.message.room is None or not self._allowed(attempt):
            yield None
            return
        key = claim.turn.delivery.delivery_id
        self._live[key] = attempt
        try:
            yield attempt.token
        finally:
            if self._live.get(key) is attempt:
                del self._live[key]
            if attempt.pending:
                attempt.pending.cancel()

    def read(self, room: RoomAddress, target: dict) -> dict:
        """只返回当前代次的正文与思考片段，空版本让观察者立即撤回旧草稿。"""
        key = target["delivery_id"]
        empty = {"delivery_id": key, "revision": "", "text": None, "truncated": False}
        attempt = self._live.get(key)
        if attempt is None:
            return empty
        claim = attempt.claim
        turn = claim.turn
        if (
            room != turn.message.room
            or target["agent_id"] != claim.run.agent_id
            or target["instance_id"] != claim.run.instance_id
            or target["generation"] != turn.delivery.execution_generation
            or target["turn_id"] != turn.turn_id
            or target["branch_id"] != turn.delivery.branch_id
            or not self._allowed(attempt)
        ):
            return empty
        attempt.interested_until = asyncio.get_running_loop().time() + 0.45
        if attempt.pending is None or attempt.pending.done():
            attempt.pending = asyncio.create_task(attempt.observe())
        if not attempt.revision:
            return empty
        return {
            "delivery_id": key,
            "revision": attempt.revision,
            "text": None if target["after"] == attempt.revision else attempt.text,
            "truncated": attempt.truncated,
            **(attempt.thinking if target["after"] != attempt.revision else {}),
        }
