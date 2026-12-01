from dataclasses import replace
from datetime import timedelta

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_WHITE,
    DOMAIN as LIGHT_DOMAIN,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.ascend_dauer.protocol import cmd_color, cmd_white

from .conftest import SOLID_BLUE

ENTITY = "light.ascend"
SCENE8 = bytes.fromhex(
    "e1210064080001642800000000000007006464000013e46400001e646400003c64640000"
    "7864640000696464000088e4640000"
)


async def _turn_on(hass, **data):
    await hass.services.async_call(
        LIGHT_DOMAIN, "turn_on", {ATTR_ENTITY_ID: ENTITY, **data}, blocking=True
    )


async def test_turn_on_no_args_sends_power_only(hass, setup_entry, fake_client):
    await _turn_on(hass)
    assert fake_client.sent == [b"\x71\x23"]


async def test_brightness_one_maps_to_v1(hass, setup_entry, fake_client):
    await _turn_on(hass, **{ATTR_BRIGHTNESS: 1})
    assert fake_client.sent[-1][7 + 2] == 1  # first slot's V byte


async def test_hs_color_sends_cmd_color(hass, setup_entry, fake_client):
    await _turn_on(hass, **{ATTR_HS_COLOR: (120, 100), ATTR_BRIGHTNESS: 255})
    assert fake_client.sent[-1] == cmd_color(120, 100, 100)


async def test_white_mode_sends_cmd_white(hass, setup_entry, fake_client):
    await _turn_on(hass, **{ATTR_WHITE: 128})
    assert fake_client.sent[-1] == cmd_white(50)


async def test_effect_sends_scene_payload(hass, setup_entry, fake_client):
    await _turn_on(hass, **{ATTR_EFFECT: "Carnival"})
    assert fake_client.sent[-1] == SCENE8


async def test_push_update_changes_entity_state(hass, setup_entry, fake_client):
    fake_client.push(replace(SOLID_BLUE, hue=120.0))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["hs_color"] == (120.0, 100.0)


async def test_disconnect_marks_unavailable_then_recovers(hass, setup_entry, fake_client, monkeypatch):
    monkeypatch.setattr("custom_components.ascend_dauer.coordinator.RECONNECT_DELAYS", (0, 0))
    fake_client.fail = True
    fake_client.push(None)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_UNAVAILABLE
    fake_client.fail = False
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "on"


async def test_set_scene_service(hass, setup_entry, fake_client):
    await hass.services.async_call(
        "ascend_dauer", "set_scene",
        {ATTR_ENTITY_ID: ENTITY, "type": 8, "speed": 40, "brightness": 100,
         "colors": [[0, 100, 100], [240, 100, 100]]},
        blocking=True,
    )
    assert fake_client.sent[-1] == bytes.fromhex(
        "e1210064080001642800000000000002" "0064640000" "7864640000"
    )


async def test_white_state_from_controller(hass, setup_entry, fake_client):
    fake_client.push(replace(SOLID_BLUE, hue=0.0, saturation=0, white_level=100))
    await hass.async_block_till_done()
    st = hass.states.get(ENTITY)
    assert (st.attributes["color_mode"], st.attributes["brightness"]) == ("white", 255)


async def test_brightness_kept_when_controller_reports_stale_value(hass, setup_entry, fake_client):
    await _turn_on(hass, **{ATTR_BRIGHTNESS: 64})  # V=25; controller keeps reporting V=100
    fake_client.push(SOLID_BLUE)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["brightness"] == 64


async def test_color_change_elsewhere_drops_kept_brightness(hass, setup_entry, fake_client):
    await _turn_on(hass, **{ATTR_BRIGHTNESS: 64})
    fake_client.push(replace(SOLID_BLUE, hue=120.0))  # app picked a new color
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["brightness"] == 255


async def test_effect_name_follows_last_sent_scene_with_shared_type(hass, setup_entry, fake_client):
    # "Disneyland" and "Carnival" share an identical payload (type 0x08, speed 40)
    await _turn_on(hass, **{ATTR_EFFECT: "Disneyland"})
    fake_client.push(replace(SOLID_BLUE, mode=0x25, effect=0x08, speed=40))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["effect"] == "Disneyland"


async def test_ambiguous_scene_from_app_shows_no_name(hass, setup_entry, fake_client):
    fake_client.push(replace(SOLID_BLUE, mode=0x25, effect=0x66, speed=80))  # many scenes
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["effect"] is None


async def test_static_scene_reported_as_mode_61_shows_effect(hass, setup_entry, fake_client):
    # Static multi-color scenes (e.g. Christmas 2, type 0x66) report mode 0x61 + their type;
    # a plain solid color reports mode 0x61 + 0x01.
    await _turn_on(hass, **{ATTR_EFFECT: "Christmas 2"})
    fake_client.push(replace(SOLID_BLUE, mode=0x61, effect=0x66, speed=80))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["effect"] == "Christmas 2"


async def test_brightness_during_known_scene_resends_scene(hass, setup_entry, fake_client):
    from custom_components.ascend_dauer.protocol import cmd_scene, parse_scene

    await _turn_on(hass, **{ATTR_EFFECT: "Carnival"})
    fake_client.push(replace(SOLID_BLUE, mode=0x25, effect=0x08, speed=40))
    await hass.async_block_till_done()
    await _turn_on(hass, **{ATTR_BRIGHTNESS: 128})
    expected = cmd_scene(replace(parse_scene(SCENE8), brightness=50))
    assert fake_client.sent[-1] == expected
    fake_client.push(replace(SOLID_BLUE, mode=0x25, effect=0x08, speed=40))
    await hass.async_block_till_done()
    st = hass.states.get(ENTITY)
    assert (st.attributes["effect"], st.attributes["brightness"]) == ("Carnival", 128)


async def test_brightness_during_unknown_scene_is_refused(hass, setup_entry, fake_client):
    import pytest
    from homeassistant.exceptions import HomeAssistantError

    fake_client.push(replace(SOLID_BLUE, mode=0x25, effect=0x66, speed=80))  # app scene
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError):
        await _turn_on(hass, **{ATTR_BRIGHTNESS: 128})
    assert fake_client.sent == []


async def test_set_scene_clears_last_effect(hass, setup_entry, fake_client):
    await _turn_on(hass, **{ATTR_EFFECT: "Disneyland"})
    await hass.services.async_call(
        "ascend_dauer", "set_scene",
        {ATTR_ENTITY_ID: ENTITY, "type": 8, "speed": 40, "colors": [[0, 100, 100]]},
        blocking=True,
    )
    fake_client.push(replace(SOLID_BLUE, mode=0x25, effect=0x08, speed=40))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["effect"] is None


async def test_failed_effect_send_does_not_claim_scene(hass, setup_entry, fake_client):
    import pytest
    from homeassistant.exceptions import HomeAssistantError

    fake_client.fail = True
    with pytest.raises(HomeAssistantError):
        await _turn_on(hass, **{ATTR_EFFECT: "Disneyland"})
    fake_client.fail = False
    fake_client.push(replace(SOLID_BLUE, mode=0x25, effect=0x08, speed=40))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["effect"] is None


async def test_dropped_connection_reconnects_without_going_unavailable(hass, setup_entry, fake_client):
    fake_client.push(None)  # socket dropped, controller still reachable
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "on"


async def test_effect_name_shown_right_after_selecting_it(hass, setup_entry, fake_client):
    fake_client.state = replace(SOLID_BLUE, mode=0x61, effect=0x66, speed=80)  # poll answer
    await _turn_on(hass, **{ATTR_EFFECT: "Christmas 2"})
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["effect"] == "Christmas 2"


async def test_unknown_effect_is_a_validation_error(hass, setup_entry, fake_client):
    """Review #7."""
    import pytest
    from homeassistant.exceptions import ServiceValidationError

    with pytest.raises(ServiceValidationError):
        await _turn_on(hass, **{ATTR_EFFECT: "nope"})
    assert fake_client.sent == []


async def test_failed_brightness_send_is_not_kept(hass, setup_entry, fake_client):
    """Review #8."""
    import pytest
    from homeassistant.exceptions import HomeAssistantError

    fake_client.fail = True
    with pytest.raises(HomeAssistantError):
        await _turn_on(hass, **{ATTR_BRIGHTNESS: 64})
    fake_client.fail = False
    fake_client.push(SOLID_BLUE)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["brightness"] == 255


async def test_colour_command_clears_last_effect(hass, setup_entry, fake_client):
    """Review #9: Christmas 1 (03/80) then a colour; app later picks New Year (also 03/80)."""
    await _turn_on(hass, **{ATTR_EFFECT: "Christmas 1"})
    await _turn_on(hass, **{ATTR_HS_COLOR: (120, 100)})
    fake_client.push(replace(SOLID_BLUE, mode=0x25, effect=0x03, speed=80))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["effect"] is None


async def test_set_scene_rejects_out_of_range_colour(hass, setup_entry, fake_client):
    """Review #13."""
    import pytest
    import voluptuous as vol

    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            "ascend_dauer", "set_scene",
            {ATTR_ENTITY_ID: ENTITY, "type": 8, "colors": [[0, 150, 100]]},
            blocking=True,
        )
    assert fake_client.sent == []
