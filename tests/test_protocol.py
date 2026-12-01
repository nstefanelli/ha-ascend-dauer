"""Protocol tests. Byte strings are verbatim from the Ascend app capture (2026-11-30)."""

from custom_components.ascend_dauer.protocol import (
    AscendState,
    FrameBuffer,
    cmd_color,
    cmd_power,
    cmd_scene,
    cmd_state_query,
    cmd_white,
    parse_scene,
    parse_state,
    wrap,
)

S1 = bytes.fromhex("ea810100b61523250264f0b46464ff000500140000002014000003")
SCENE8 = bytes.fromhex(
    "e1210064080001642800000000000007006464000013e46400001e646400003c64640000"
    "7864640000696464000088e4640000"
)
SCENE3 = bytes.fromhex(
    "e1210064030001645000000000000005006464000019e46400003be464000066e4640000"
    "8564640000"
)


def test_wrap_matches_app_capture():
    assert wrap(b"\x71\x24", 0x29) == bytes.fromhex("b0b1b2b3000102290002712489")
    assert wrap(bytes.fromhex("ea818a8b"), 0x28) == bytes.fromhex(
        "b0b1b2b3000102280004ea818a8b75"
    )


def test_power_and_query():
    assert cmd_power(True) == b"\x71\x23"
    assert cmd_power(False) == b"\x71\x24"
    assert cmd_state_query() == bytes.fromhex("ea818a8b")


def test_color_blue_matches_app():
    assert cmd_color(240, 100, 100) == bytes.fromhex("e1220000000014") + bytes.fromhex(
        "7864640000"
    ) * 20


def test_white_matches_app():
    assert cmd_white(92) == bytes.fromhex("e1220000000014") + bytes.fromhex(
        "006400005c"
    ) * 20


def test_scene_round_trip():
    for raw in (SCENE8, SCENE3):
        assert cmd_scene(parse_scene(raw)) == raw
    sc = parse_scene(SCENE8)
    assert (sc.type, sc.brightness, sc.speed, len(sc.colors)) == (0x08, 0x64, 0x28, 7)


def test_parse_state():
    st = parse_state(S1)
    assert st == AscendState(
        is_on=True, mode=0x25, effect=0x02, speed=0x64,
        hue=0.0, saturation=100, value=100, model=0xB6, white_level=None,
    )
    assert parse_state(S1.replace(b"\x23\x25", b"\x24\x25", 1)).is_on is False
    assert parse_state(b"\x71\x23") is None


def test_framebuffer_split_and_coalesced():
    w1 = bytes.fromhex("b0b1b2b300010228001b") + S1 + bytes([0xAC])
    fb = FrameBuffer()
    assert fb.feed(w1[:7]) == []
    assert fb.feed(w1[7:] + S1) == [S1, S1]  # wrapped then bare push in one read


def test_framebuffer_resyncs_on_garbage():
    fb = FrameBuffer()
    assert fb.feed(b"\x00\x01" + S1) == [S1]


WHITE100 = bytes.fromhex("ea810100b61523610128f000006400640500140000002014000003")


def test_parse_state_white_mode():
    st = parse_state(WHITE100)
    assert (st.mode, st.white_level, st.saturation) == (0x61, 100, 0)



def test_scene_round_trip_keeps_header_bytes():
    raw = bytes.fromhex("e1210064020201645000000000000001" "0064640000")
    assert cmd_scene(parse_scene(raw)) == raw


def test_framebuffer_ignores_stray_b0_with_bogus_length():
    fb = FrameBuffer()
    assert fb.feed(b"\xb0\x00\x00\x00\x00\x00\x00\x00\x30\x00" + S1) == [S1]


def test_framebuffer_stray_ea_does_not_eat_next_frame():
    """Review #11."""
    w1 = bytes.fromhex("b0b1b2b300010228001b") + S1 + bytes([0xAC])
    assert FrameBuffer().feed(b"\xea\x00" + w1) == [S1]
