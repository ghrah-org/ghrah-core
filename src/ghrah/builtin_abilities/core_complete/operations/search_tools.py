"""受管工具发现。"""

from functools import partial

from ghrah.builtin_abilities.core_managed_discovery.discovery import Discovery
from ghrah.legacy.ability.records import ToolHandler
from ghrah.legacy.ability.system_entries import Core06


def handler(discovery: Discovery) -> ToolHandler:
    """按本版入口核对领取快照和活动调用。"""
    return partial(discovery.search_tools, entry=Core06.SEARCH_TOOLS)
