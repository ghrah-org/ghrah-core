"""受管模型流式生成过程中的易失内存预览表，不写入持久消息链。"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Any

MAX_PREVIEW_TEXT_BYTES = 12_000
MAX_PREVIEW_REASONING_BYTES = 3_000
MAX_TOOL_NAMES = 16
MAX_ENTRIES = 256
TTL_SECONDS = 120.0


def _truncate_utf8(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore")


@dataclass(slots=True)
class _PreviewEntry:
    call_id: str
    seq: int
    text: str
    reasoning: str
    tool_names: tuple[str, ...]
    updated_at: float


class GenerationPreviewStore:
    """按 (agent_id, turn_id, delivery_id, generation) 缓存最近一帧流式预览。"""

    def __init__(self, *, ttl_seconds: float = TTL_SECONDS) -> None:
        self._ttl = ttl_seconds
        self._entries: dict[tuple[str, str, str, int], _PreviewEntry] = {}

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._entries.items() if now - v.updated_at > self._ttl]
        for key in expired:
            self._entries.pop(key, None)
        if len(self._entries) > MAX_ENTRIES:
            oldest = sorted(self._entries.items(), key=lambda pair: pair[1].updated_at)
            for key, _ in oldest[: len(self._entries) - MAX_ENTRIES]:
                self._entries.pop(key, None)

    def update(self, agent_id: str, payload: dict[str, Any]) -> bool:
        """接收工作进程上报的单帧流式预览；终态 done=True 立即清理。"""
        if not isinstance(payload, dict):
            return False
        turn_id = payload.get("turn_id")
        delivery_id = payload.get("delivery_id")
        call_id = payload.get("call_id")
        generation = payload.get("generation")
        seq = payload.get("seq", 0)
        done = payload.get("done", False)
        if (
            not isinstance(agent_id, str)
            or not agent_id
            or not isinstance(turn_id, str)
            or not 1 <= len(turn_id) <= 64
            or not isinstance(delivery_id, str)
            or not 1 <= len(delivery_id) <= 64
            or not isinstance(call_id, str)
            or not 1 <= len(call_id) <= 64
            or type(generation) is not int
            or generation < 1
            or type(seq) is not int
            or seq < 0
            or type(done) is not bool
        ):
            return False

        now = monotonic()
        self._prune(now)
        key = (agent_id, turn_id, delivery_id, generation)
        existing = self._entries.get(key)
        if done:
            if existing is not None and existing.call_id == call_id:
                self._entries.pop(key, None)
            return True

        text = payload.get("text", "")
        reasoning = payload.get("reasoning", "")
        raw_tools = payload.get("tool_names", ())
        if (
            not isinstance(text, str)
            or not isinstance(reasoning, str)
            or not isinstance(raw_tools, (list, tuple))
        ):
            return False
        tool_names = tuple(
            name.strip()[:64] for name in raw_tools if isinstance(name, str) and name.strip()
        )[:MAX_TOOL_NAMES]

        if existing is not None and existing.call_id == call_id and seq < existing.seq:
            return False

        self._entries[key] = _PreviewEntry(
            call_id=call_id,
            seq=seq,
            text=_truncate_utf8(text, MAX_PREVIEW_TEXT_BYTES),
            reasoning=_truncate_utf8(reasoning, MAX_PREVIEW_REASONING_BYTES),
            tool_names=tool_names,
            updated_at=now,
        )
        return True

    def get(
        self, agent_id: str, turn_id: str, delivery_id: str, generation: int
    ) -> dict[str, Any] | None:
        """读取仍有效的活动轮次预览快照；不存在或超时返回 None。"""
        key = (agent_id, turn_id, delivery_id, generation)
        entry = self._entries.get(key)
        if entry is None:
            return None
        if monotonic() - entry.updated_at > self._ttl:
            self._entries.pop(key, None)
            return None
        if not entry.text and not entry.reasoning and not entry.tool_names:
            return None
        return {
            "seq": entry.seq,
            "text": entry.text,
            "reasoning": entry.reasoning,
            "tool_names": list(entry.tool_names),
        }
