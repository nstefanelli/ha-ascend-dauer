"""Light entity for an Ascend controller."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import voluptuous as vol

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_WHITE,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.device_registry import DeviceInfo, format_mac
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util.color import brightness_to_value, value_to_brightness

from . import AscendConfigEntry
from .const import CONF_MAC, DOMAIN, MANUFACTURER, MODEL
from .coordinator import AscendCoordinator
from .protocol import (
    MODE_SOLID,
    Scene,
    cmd_color,
    cmd_power,
    cmd_scene,
    cmd_white,
    is_scene,
)

_PCT = vol.All(vol.Coerce(float), vol.Range(0, 100))
_COLOR = vol.ExactSequence([vol.All(vol.Coerce(float), vol.Range(0, 360)), _PCT, _PCT])
SET_SCENE_SCHEMA = {
    vol.Required("type"): vol.All(vol.Coerce(int), vol.Range(0, 255)),
    vol.Optional("speed", default=50): vol.All(vol.Coerce(int), vol.Range(0, 100)),
    vol.Optional("brightness", default=100): vol.All(vol.Coerce(int), vol.Range(0, 100)),
    vol.Required("colors"): vol.All(cv.ensure_list, [_COLOR], vol.Length(min=1, max=32)),
}


LEVEL_RANGE = (1, 100)  # device brightness/value byte


def _pct(brightness: int) -> int:
    """HA brightness 1-255 -> device level 1-100 (a lit value never rounds to 0)."""
    return max(1, round(brightness_to_value(LEVEL_RANGE, brightness)))


async def async_setup_entry(
    hass: HomeAssistant, entry: AscendConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([AscendLight(entry.runtime_data, entry)])
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service("set_scene", SET_SCENE_SCHEMA, "async_set_scene")


class AscendLight(CoordinatorEntity[AscendCoordinator], LightEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_color_modes = {ColorMode.HS, ColorMode.WHITE}
    _attr_supported_features = LightEntityFeature.EFFECT

    def __init__(self, coordinator: AscendCoordinator, entry: AscendConfigEntry) -> None:
        super().__init__(coordinator)
        mac = entry.data[CONF_MAC]
        self._attr_unique_id = mac
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac)},
            connections={("mac", format_mac(mac))},
            name=entry.title,
            manufacturer=MANUFACTURER,
            model=MODEL,
        )
        self._attr_effect_list = list(coordinator.scenes)
        # The controller applies brightness-only changes but keeps reporting the
        # old level. Keep the HA brightness we sent while the reported
        # color/scene still matches; anything else means someone else changed it.
        self._kept: tuple[tuple, int] | None = None
        self._last_effect: str | None = None

    def _key(self) -> tuple:
        data = self.coordinator.data
        if data.white_level is not None:
            return ("white",)
        if is_scene(data):
            return ("scene", data.effect, data.speed)
        return (data.mode, data.hue, data.saturation)

    def _reported_brightness(self) -> int:
        data = self.coordinator.data
        level = data.white_level if data.white_level is not None else data.value
        return value_to_brightness(LEVEL_RANGE, level) if level > 0 else 0

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.is_on

    @property
    def color_mode(self) -> ColorMode:
        return ColorMode.WHITE if self.coordinator.data.white_level is not None else ColorMode.HS

    @property
    def brightness(self) -> int:
        if self._kept is not None and self._kept[0] == self._key():
            return self._kept[1]
        return self._reported_brightness()

    @property
    def hs_color(self) -> tuple[float, float] | None:
        data = self.coordinator.data
        if data.white_level is not None:
            return None
        return (data.hue, float(data.saturation))

    @property
    def effect(self) -> str | None:
        data = self.coordinator.data
        if not is_scene(data):
            return None
        # The controller reports only type + speed, which many scenes share.
        matches = [
            n
            for n, s in self.coordinator.scenes.items()
            if s.type == data.effect and s.speed == data.speed
        ]
        if self._last_effect in matches:
            return self._last_effect
        return matches[0] if len(matches) == 1 else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        cmds: list[bytes] = []
        effect = self._last_effect
        kept = self._kept  # applied only once the controller accepted the command
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        if ATTR_EFFECT in kwargs or (
            ATTR_HS_COLOR not in kwargs
            and ATTR_WHITE not in kwargs
            and brightness is not None
            and is_scene(self.coordinator.data)
        ):
            # A new scene, or a brightness change on the running scene: resend it.
            effect = kwargs.get(ATTR_EFFECT) or self.effect
            if effect is None:
                raise HomeAssistantError(
                    "This scene was started outside Home Assistant, so its brightness "
                    "can't be changed here. Select it as an effect first."
                )
            if effect not in self.coordinator.scenes:
                raise ServiceValidationError(f"Unknown Ascend scene: {effect}")
            scene = self.coordinator.scenes[effect]
            if brightness is not None:
                scene = replace(scene, brightness=_pct(brightness))
                kept = (("scene", scene.type, scene.speed), brightness)
            else:
                kept = None
            cmds.append(cmd_scene(scene))
        elif ATTR_WHITE in kwargs:
            effect = None
            kept = (("white",), kwargs[ATTR_WHITE])
            cmds.append(cmd_white(_pct(kwargs[ATTR_WHITE])))
        elif ATTR_HS_COLOR in kwargs or brightness is not None:
            effect = None
            brightness = brightness if brightness is not None else (self.brightness or 255)
            level = _pct(brightness)
            if ATTR_HS_COLOR not in kwargs and self.color_mode == ColorMode.WHITE:
                kept = (("white",), brightness)
                cmds.append(cmd_white(level))
            else:
                hue, sat = kwargs.get(ATTR_HS_COLOR, self.hs_color or (0.0, 0.0))
                # Key as the controller will report it: hue stored as H/2.
                kept = ((MODE_SOLID, float(round(hue / 2) % 180 * 2), round(sat)), brightness)
                cmds.append(cmd_color(hue, sat, level))
        if not cmds or not self.is_on:
            cmds.append(cmd_power(True))
        await self.coordinator.async_send(*cmds)
        # Only after the controller accepted it.
        self._last_effect = effect
        self._kept = kept
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_send(cmd_power(False))

    async def async_set_scene(
        self, type: int, speed: int, brightness: int, colors: list[list[float]]
    ) -> None:
        scene = Scene(
            type=type,
            brightness=brightness,
            speed=speed,
            colors=tuple((round(h / 2) % 180, round(s), round(v), 0, 0) for h, s, v in colors),
        )
        self._kept = None
        cmds = [cmd_scene(scene)]
        if not self.is_on:
            cmds.append(cmd_power(True))
        await self.coordinator.async_send(*cmds)
        self._last_effect = None  # custom scene: no named effect
        self.async_write_ha_state()
