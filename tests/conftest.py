"""Shared fixtures: a fake AscendClient patched into the integration."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ascend_dauer.const import CONF_MAC, DOMAIN
from custom_components.ascend_dauer.protocol import parse_state

S1 = bytes.fromhex("ea810100b61523250264f0b46464ff000500140000002014000003")
BASE_STATE = parse_state(S1)
SOLID_BLUE = replace(BASE_STATE, mode=0x61, effect=1, hue=240.0)
MAC = "8CE807000001"
HOST = "192.0.2.167"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


class FakeClient:
    def __init__(self, host: str, port: int = 5577) -> None:
        self.host = host
        self.sent: list[bytes] = []
        self.state = SOLID_BLUE
        self.fail = False
        self.callbacks = []

    def register_callback(self, cb):
        self.callbacks.append(cb)
        return lambda: cb in self.callbacks and self.callbacks.remove(cb)

    def push(self, state):
        for cb in list(self.callbacks):
            cb(state)

    async def send(self, inner: bytes) -> None:
        if self.fail:
            raise OSError("down")
        self.sent.append(inner)

    async def query_state(self, timeout: float = 3.0):
        if self.fail:
            raise TimeoutError
        return self.state

    async def close(self) -> None:
        pass


@pytest.fixture
def fake_client():
    client = FakeClient(HOST)
    with patch("custom_components.ascend_dauer.AscendClient", return_value=client):
        yield client


@pytest.fixture
async def setup_entry(hass, fake_client):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=MAC, data={"host": HOST, CONF_MAC: MAC}, title="Ascend"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
