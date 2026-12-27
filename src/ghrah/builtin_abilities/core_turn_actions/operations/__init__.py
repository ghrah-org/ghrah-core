"""按精确版本派发内建的默认工具动作。"""

from ghrah.builtin_abilities.core_turn_actions.operations.bind_member import bind_member
from ghrah.builtin_abilities.core_turn_actions.operations.unbind_member import unbind_member
from ghrah.legacy.ability.access import AbilityAccess
from ghrah.legacy.ability.records import JsonValue
from ghrah.legacy.ability.system_entries import BIND_ACTIONS, UNBIND_ACTIONS
from ghrah.legacy.agents.entity.managed_tools import LogicalToolCall
from ghrah.legacy.agents.entity.tool_invocation import ManagedInvocation
from ghrah.legacy.communication.records import DeliveryClaim
from ghrah.legacy.errors import CoreError

__all__ = ["update_default_tools"]


def update_default_tools(
    abilities: AbilityAccess,
    claim: DeliveryClaim,
    item: LogicalToolCall,
    invocation: ManagedInvocation,
) -> JsonValue:
    """按专用动作授权和账本目标分派默认绑定更新。"""
    if invocation.ref in BIND_ACTIONS:
        return bind_member(abilities, claim, item, invocation)
    if invocation.ref in UNBIND_ACTIONS:
        return unbind_member(abilities, claim, item, invocation)
    raise CoreError("ABILITY_DENIED", "该引用不是默认工具绑定动作")
