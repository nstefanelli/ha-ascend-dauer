from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType

from custom_components.ascend_dauer.client import Discovered
from custom_components.ascend_dauer.const import CONF_MAC, DOMAIN

from .conftest import BASE_STATE, HOST, MAC, FakeClient

DISC = [Discovered(HOST, MAC, "AK001-ZJ21413")]


async def _run_flow(hass, discovered, state, user_input=None):
    client = FakeClient(HOST)
    client.state = state
    with (
        patch("custom_components.ascend_dauer.config_flow.discover", return_value=discovered),
        patch("custom_components.ascend_dauer.config_flow.AscendClient", return_value=client),
        patch("custom_components.ascend_dauer.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.FORM
        return await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input or {"host": HOST}
        )


async def test_user_flow_discovered_device_creates_entry(hass):
    result = await _run_flow(hass, DISC, BASE_STATE)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"host": HOST, CONF_MAC: MAC}
    assert result["result"].unique_id == MAC


async def test_manual_ip_rejects_non_b6_model(hass):
    from dataclasses import replace

    result = await _run_flow(hass, DISC, replace(BASE_STATE, model=0xA3))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "not_ascend"}


async def test_no_discovery_reply_is_cannot_connect(hass):
    result = await _run_flow(hass, [], BASE_STATE)
    assert result["errors"] == {"base": "cannot_connect"}


async def test_name_field_sets_entry_title(hass):
    result = await _run_flow(hass, DISC, BASE_STATE, {"host": HOST, "name": "Ascend Rear"})
    assert result["title"] == "Ascend Rear"


async def test_form_suggests_unconfigured_controller(hass):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    MockConfigEntry(domain=DOMAIN, unique_id=MAC, data={"host": HOST, CONF_MAC: MAC}).add_to_hass(hass)
    rear = Discovered("192.0.2.168", "8CE807000003", "AK001-ZJ21413")
    with patch("custom_components.ascend_dauer.config_flow.discover", return_value=[DISC[0], rear]):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
    schema = result["data_schema"].schema
    defaults = {str(k): k.default() for k in schema}
    assert defaults["host"] == "192.0.2.168"


async def test_discovery_oserror_is_cannot_connect(hass):
    with (
        patch("custom_components.ascend_dauer.config_flow.discover", side_effect=OSError("no route")),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": "192.0.2."})
    assert result["errors"] == {"base": "cannot_connect"}


def _dhcp(ip, mac):
    from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

    return DhcpServiceInfo(ip=ip, hostname="zengge-0f2a25", macaddress=mac.lower())


async def test_dhcp_updates_host_of_known_controller(hass):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, unique_id=MAC, data={"host": HOST, CONF_MAC: MAC})
    entry.add_to_hass(hass)
    with patch("custom_components.ascend_dauer.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=_dhcp("192.0.2.99", MAC)
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["host"] == "192.0.2.99"


async def test_dhcp_new_controller_confirm_creates_entry(hass):
    client = FakeClient("192.0.2.205")
    client.state = BASE_STATE
    with (
        patch("custom_components.ascend_dauer.config_flow.AscendClient", return_value=client),
        patch("custom_components.ascend_dauer.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=_dhcp("192.0.2.205", "8CE807000002")
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "discovery_confirm"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "Ascend Rear"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Ascend Rear"
    assert result["data"] == {"host": "192.0.2.205", CONF_MAC: "8CE807000002"}


async def test_dhcp_non_ascend_zengge_device_aborts(hass):
    from dataclasses import replace

    client = FakeClient("192.0.2.50")
    client.state = replace(BASE_STATE, model=0xA3)
    with patch("custom_components.ascend_dauer.config_flow.AscendClient", return_value=client):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=_dhcp("192.0.2.50", "8CE807AAAAAA")
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_ascend"


async def _reconfigure(hass, discovered):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, unique_id=MAC, data={"host": HOST, CONF_MAC: MAC})
    entry.add_to_hass(hass)
    client = FakeClient("192.0.2.99")
    client.state = BASE_STATE
    with (
        patch("custom_components.ascend_dauer.config_flow.discover", return_value=discovered),
        patch("custom_components.ascend_dauer.config_flow.AscendClient", return_value=client),
        patch("custom_components.ascend_dauer.async_setup_entry", return_value=True),
    ):
        result = await entry.start_reconfigure_flow(hass)
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": "192.0.2.99"})
    return entry, result


async def test_reconfigure_changes_host(hass):
    entry, result = await _reconfigure(hass, [Discovered("192.0.2.99", MAC, "AK001-ZJ21413")])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == "192.0.2.99"


async def test_reconfigure_rejects_a_different_controller(hass):
    entry, result = await _reconfigure(hass, [Discovered("192.0.2.99", "8CE807000002", "AK001-ZJ21413")])
    assert result["errors"] == {"base": "wrong_device"}
    assert entry.data["host"] == HOST
