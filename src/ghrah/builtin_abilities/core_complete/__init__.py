"""内建 Core 完整版。只有四个查询需要注册本地宿主处理器。"""

from ghrah.builtin_abilities.core_managed_discovery.discovery import Discovery
from ghrah.legacy.ability.package.library import AbilityLibrary
from ghrah.legacy.ability.records import ToolHandler, ToolRef
from ghrah.legacy.ability.system_entries import Core06
from ghrah.legacy.core import Core

from .operations import branch_info, describe_tool, read_payload, search_tools


def handlers(core: Core, library: AbilityLibrary) -> dict[ToolRef, ToolHandler]:
    """把本版的精确查询入口接入当前 Core，不查询其他版本的授权或路由。"""
    discovery = Discovery(core, library)
    return {
        Core06.BRANCH_INFO: branch_info.handler(core, library),
        Core06.READ_PAYLOAD: read_payload.handler(core),
        Core06.SEARCH_TOOLS: search_tools.handler(discovery),
        Core06.DESCRIBE_TOOL: describe_tool.handler(discovery),
    }
