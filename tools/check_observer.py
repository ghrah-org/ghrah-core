# SPDX-License-Identifier: Apache-2.0
"""在隔离的已安装环境中验证无 UI 装配和独立客户端登记。"""

import argparse
import asyncio
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock

from ghrah.ability_management.publication import resolve_publisher
from ghrah.ability_management.service import AbilityManagement
from ghrah_kernel.provider import ProviderResult

PUBLICATION = {"path": "/observer", "descriptor": {"component": "core-abilities"}}
CONFIG = {"observer_publication": PUBLICATION}


def _headless() -> None:
    assert resolve_publisher({}) is None
    with TemporaryDirectory() as directory:
        try:
            AbilityManagement(None, {**CONFIG, "data_dir": directory})
        except ValueError as exc:
            if "发布客户端" not in str(exc):
                raise
        else:
            raise AssertionError("未安装发布客户端时不应接受 UI 配置")
        assert not list(Path(directory).iterdir())
    print("无界面装配通过，缺少客户端时在业务库写入前拒绝登记")


async def _client() -> None:
    from ghrah_observer_client import REGISTRY_CONTRACT, publish_ui

    assert REGISTRY_CONTRACT == "ghrah.observer.registry/v1"
    assert find_spec("ghrah_observer_backend.server") is None
    publisher = resolve_publisher(CONFIG)
    assert publisher is publish_ui
    service = SimpleNamespace(_config=CONFIG, _publisher=publisher)
    caller = AsyncMock()
    caller.open_receipt.return_value = {"handle_id": "h", "domain_id": "web"}
    arguments = {"generation": 1, "observer_domain": "web"}
    for changed, effect in ((True, "EFFECT_OCCURRED"), (False, "NO_EFFECT")):
        reply = {"registered": True, "changed": changed}
        caller.call.return_value = reply
        result = await AbilityManagement.publish(service, caller, arguments)
        assert result == ProviderResult(reply, effect)
        caller.open_receipt.assert_awaited_once_with("/observer", actions=["register"])
        caller.call.assert_awaited_once_with(
            "h", "register", PUBLICATION["descriptor"] | {"generation": 1}
        )
        caller.close.assert_awaited_once_with("h")
        caller.reset_mock()
    print("独立客户端首次登记和重复登记通过，未安装 Observer 服务端")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", action="store_true")
    if not __debug__:
        parser.error("需要启用断言")
    if parser.parse_args().client:
        asyncio.run(_client())
    else:
        _headless()
