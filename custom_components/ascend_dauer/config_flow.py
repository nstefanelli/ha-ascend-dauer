"""Config flow: confirm the address answers as an Ascend controller."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_NAME

from .client import AscendClient, discover
from .const import CONF_MAC, DOMAIN
from .protocol import MODEL_ID

DEFAULT_NAME = "Ascend"


async def _is_ascend(host: str) -> str | None:
    """Return None if host answers as an Ascend controller, else an error key."""
    client = AscendClient(host)
    try:
        state = await client.query_state()
    except (OSError, TimeoutError):
        return "cannot_connect"
    finally:
        await client.close()
    return None if state.model == MODEL_ID else "not_ascend"


async def _probe(host: str) -> tuple[str | None, str | None]:
    """Return (mac, error) for an Ascend controller at host."""
    try:
        found = await discover(timeout=2.0, address=host)
    except OSError:
        found = []
    if not found:
        return None, "cannot_connect"
    return found[0].mac, await _is_ascend(host)


class AscendConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._mac: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        default_host = ""
        default_name = DEFAULT_NAME
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            mac, error = await _probe(host)
            if error is None and mac is not None:
                await self.async_set_unique_id(mac)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                return self.async_create_entry(
                    title=user_input.get(CONF_NAME, "").strip() or DEFAULT_NAME,
                    data={CONF_HOST: host, CONF_MAC: mac},
                )
            errors["base"] = error or "cannot_connect"
            default_host = host
            default_name = user_input.get(CONF_NAME, default_name)
        else:
            configured = self._async_current_ids()
            try:
                found = await discover(timeout=2.0)
            except OSError:
                found = []
            fresh = [d for d in found if d.mac not in configured]
            if fresh:
                default_host = fresh[0].ip
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=default_host): str,
                    vol.Optional(CONF_NAME, default=default_name): str,
                }
            ),
            errors=errors,
        )

    async def async_step_dhcp(self, discovery_info: Any) -> ConfigFlowResult:
        """A controller seen via DHCP/router tracking: follow IP changes, offer new ones."""
        mac = discovery_info.macaddress.replace(":", "").upper()
        await self.async_set_unique_id(mac)
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.ip})
        if error := await _is_ascend(discovery_info.ip):
            return self.async_abort(reason=error)
        self._host, self._mac = discovery_info.ip, mac
        self.context["title_placeholders"] = {"host": discovery_info.ip}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=user_input.get(CONF_NAME, "").strip() or DEFAULT_NAME,
                data={CONF_HOST: self._host, CONF_MAC: self._mac},
            )
        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_NAME, default=DEFAULT_NAME): str}),
            description_placeholders={"host": self._host or ""},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the controller's IP address by hand."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            mac, error = await _probe(host)
            if error is None and mac != entry.unique_id:
                error = "wrong_device"
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host}
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {vol.Required(CONF_HOST, default=entry.data[CONF_HOST]): str}
            ),
            errors=errors,
        )
