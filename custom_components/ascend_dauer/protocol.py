"""Ascend by Dauer (Zengge AK001-ZJ21413, model 0xB6) wire protocol.

Pure encode/decode, no Home Assistant imports. Formats were decoded from the
Ascend app's own traffic; see README "Protocol".
"""

from __future__ import annotations

from dataclasses import dataclass

MODEL_ID = 0xB6
MODE_SOLID = 0x61
MODE_SCENE = 0x25
SOLID_EFFECT = 0x01  # mode 0x61 + 0x01 = plain solid color/white; other values = static scene type

_ENVELOPE = b"\xb0\xb1\xb2\xb3\x00\x01\x02"  # + seq, len hi, len lo, inner, checksum
_HEADER_LEN = 10
_STATE_PREFIX = b"\xea\x81"
_STATE_LEN = 27
_MAGIC = b"\xb0\xb1\xb2\xb3"
_MAX_INNER = 1024
_SLOTS = 20
_COLOR_HEADER = bytes([0xE1, 0x22, 0, 0, 0, 0, _SLOTS])
_SCENE_HEADER_LEN = 16


def _checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def wrap(inner: bytes, seq: int) -> bytes:
    """Wrap an inner command in the v2 envelope."""
    msg = _ENVELOPE + bytes([seq & 0xFF]) + len(inner).to_bytes(2, "big") + inner
    return msg + bytes([_checksum(msg)])


class FrameBuffer:
    """Reassemble inner messages from a TCP byte stream."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        out: list[bytes] = []
        while self._buf:
            first = self._buf[0]
            if first == 0xB0:
                if len(self._buf) < _HEADER_LEN:
                    break
                inner_len = int.from_bytes(self._buf[8:10], "big")
                if self._buf[:4] != _MAGIC or inner_len > _MAX_INNER:
                    del self._buf[0]  # not a real envelope: resync
                    continue
                total = _HEADER_LEN + inner_len + 1
                if len(self._buf) < total:
                    break
                out.append(bytes(self._buf[_HEADER_LEN : total - 1]))
                del self._buf[:total]
            elif first == 0xEA:
                if len(self._buf) < 2:
                    break
                if self._buf[1] != 0x81:
                    del self._buf[0]  # not a state frame: resync
                    continue
                if len(self._buf) < _STATE_LEN:
                    break
                out.append(bytes(self._buf[:_STATE_LEN]))
                del self._buf[:_STATE_LEN]
            else:
                del self._buf[0]  # resync on unknown byte
        return out


def cmd_power(on: bool) -> bytes:
    return b"\x71\x23" if on else b"\x71\x24"


def cmd_state_query() -> bytes:
    return b"\xea\x81\x8a\x8b"


def _solid(slot: bytes) -> bytes:
    return _COLOR_HEADER + slot * _SLOTS


def cmd_color(hue: float, sat: float, val: int) -> bytes:
    """Solid color: hue 0-360, saturation 0-100, value 0-100."""
    return _solid(bytes([round(hue / 2) % 180, round(sat), val, 0, 0]))


def cmd_white(level: int) -> bytes:
    """Solid white at level 0-100."""
    return _solid(bytes([0, 100, 0, 0, level]))


_DEFAULT_SCENE_HEADER = bytes([0xE1, 0x21, 0x00, 0x64, 0, 0x00, 0x01, 0, 0] + [0] * 7)


@dataclass(frozen=True)
class Scene:
    type: int
    brightness: int
    speed: int
    colors: tuple[tuple[int, int, int, int, int], ...]
    # Raw 16-byte header; bytes we don't model (e.g. [5:7] vary per app scene)
    # are replayed as captured.
    header: bytes = _DEFAULT_SCENE_HEADER


def parse_scene(inner: bytes) -> Scene:
    count = inner[15]
    body = inner[_SCENE_HEADER_LEN:]
    colors = tuple(tuple(body[i * 5 : i * 5 + 5]) for i in range(count))
    return Scene(
        type=inner[4],
        brightness=inner[7],
        speed=inner[8],
        colors=colors,  # type: ignore[arg-type]
        header=bytes(inner[:_SCENE_HEADER_LEN]),
    )


def cmd_scene(scene: Scene) -> bytes:
    header = bytearray(scene.header)
    header[4] = scene.type
    header[7] = scene.brightness
    header[8] = scene.speed
    header[15] = len(scene.colors)
    return bytes(header) + b"".join(bytes(c) for c in scene.colors)


@dataclass(frozen=True)
class AscendState:
    is_on: bool
    mode: int
    effect: int
    speed: int
    hue: float
    saturation: int
    value: int
    model: int
    white_level: int | None = None  # set in white mode (byte 14 != 0xFF)


def parse_state(inner: bytes) -> AscendState | None:
    if len(inner) < 20 or inner[:2] != _STATE_PREFIX:
        return None
    return AscendState(
        is_on=inner[6] == 0x23,
        mode=inner[7],
        effect=inner[8],
        speed=inner[9],
        hue=float(inner[11] * 2 % 360),
        saturation=inner[12],
        value=inner[13],
        model=inner[4],
        white_level=inner[15] if inner[14] != 0xFF else None,
    )


def is_scene(state: AscendState) -> bool:
    """Animated scenes report mode 0x25; static scenes report 0x61 with their type."""
    return state.mode == MODE_SCENE or (state.mode == MODE_SOLID and state.effect != SOLID_EFFECT)
