"""Push-first coordinator with a poll fallback."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import AscendClient
from .const import DOMAIN, POLL_SECONDS
from .protocol import AscendState, Scene

_LOGGER = logging.getLogger(__name__)

# Seconds to wait before each reconnect attempt after the socket drops.
RECONNECT_DELAYS = (0, 2, 5)


class AscendCoordinator(DataUpdateCoordinator[AscendState]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: AscendClient,
        scenes: dict[str, Scene],
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {entry.title}",
            config_entry=entry,
            update_interval=timedelta(seconds=POLL_SECONDS),
        )
        self.client = client
        self.scenes = scenes
        self._unsub = client.register_callback(self._on_push)
        self._reconnect_task: asyncio.Task | None = None

    @callback
    def _on_push(self, state: AscendState | None) -> None:
        if state is not None:
            self.async_set_updated_data(state)
        elif self._reconnect_task is None or self._reconnect_task.done():
            # Socket dropped: reconnect right away; only go unavailable if that fails.
            self._reconnect_task = self.config_entry.async_create_background_task(
                self.hass, self._async_reconnect(), f"{DOMAIN} reconnect"
            )

    async def _async_reconnect(self) -> None:
        err: Exception | None = None
        for delay in RECONNECT_DELAYS:
            if delay:
                await asyncio.sleep(delay)
            try:
                state = await self.client.query_state()
            except (OSError, TimeoutError) as exc:
                err = exc
                continue
            self.async_set_updated_data(state)
            return
        self.async_set_update_error(UpdateFailed(f"Connection to controller lost: {err}"))

    async def _async_update_data(self) -> AscendState:
        try:
            return await self.client.query_state()
        except (OSError, TimeoutError) as err:
            raise UpdateFailed(f"Controller not responding: {err}") from err

    async def async_send(self, *inners: bytes) -> None:
        try:
            for inner in inners:
                await self.client.send(inner)
        except OSError as err:
            raise HomeAssistantError(f"Could not reach the Ascend controller: {err}") from err
        await self.async_request_refresh()

    async def async_shutdown(self) -> None:
        self._unsub()
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
        await super().async_shutdown()
        await self.client.close()  # idempotent; HA may also call this on unload
