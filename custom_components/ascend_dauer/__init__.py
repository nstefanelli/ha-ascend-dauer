"""Ascend by Dauer permanent lighting."""

from __future__ import annotations

import json
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant

from .client import AscendClient
from .coordinator import AscendCoordinator
from .protocol import Scene, parse_scene

PLATFORMS = [Platform.LIGHT]
SCENES_FILE = Path(__file__).parent / "scenes.json"

type AscendConfigEntry = ConfigEntry[AscendCoordinator]


def _load_scenes() -> dict[str, Scene]:
    data = json.loads(SCENES_FILE.read_text())
    return {item["name"]: parse_scene(bytes.fromhex(item["payload"])) for item in data}


async def async_setup_entry(hass: HomeAssistant, entry: AscendConfigEntry) -> bool:
    scenes = await hass.async_add_executor_job(_load_scenes)
    client = AscendClient(entry.data[CONF_HOST])
    coordinator = AscendCoordinator(hass, entry, client, scenes)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await coordinator.async_shutdown()
        raise
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AscendConfigEntry) -> bool:
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_shutdown()
    return unloaded
