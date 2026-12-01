"""AscendClient tests against an in-process fake controller."""

import asyncio

import pytest

from custom_components.ascend_dauer.client import AscendClient, discover
from custom_components.ascend_dauer.protocol import FrameBuffer, cmd_power, wrap

pytestmark = pytest.mark.usefixtures("socket_enabled")

S1 = bytes.fromhex("ea810100b61523250264f0b46464ff000500140000002014000003")
S_SOLID = bytes.fromhex("ea810100b61523610164f0786464ff000500140000002014000003")
QUERY = bytes.fromhex("ea818a8b")


class FakeController:
    """Answers state queries with S1; records every inner message it receives."""

    def __init__(self) -> None:
        self.received: list[bytes] = []
        self.raw: list[bytes] = []
        self.writers: list[asyncio.StreamWriter] = []
        self.server: asyncio.base_events.Server | None = None
        self.port = 0

    async def start(self, port: int = 0) -> None:
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", port)
        self.port = self.server.sockets[0].getsockname()[1]

    async def _handle(self, reader, writer) -> None:
        self.writers.append(writer)
        fb = FrameBuffer()
        while data := await reader.read(1024):
            self.raw.append(data)
            for inner in fb.feed(data):
                self.received.append(inner)
                if inner == QUERY:
                    writer.write(wrap(S1, 1))
                    await writer.drain()

    async def push(self, frame: bytes) -> None:
        for w in self.writers:
            w.write(frame)
            await w.drain()

    async def stop(self) -> None:
        for w in self.writers:
            w.close()
        self.writers.clear()
        self.server.close()
        await self.server.wait_closed()


@pytest.fixture
async def fake(socket_enabled):
    f = FakeController()
    await f.start()
    yield f
    if f.server.is_serving():
        await f.stop()


async def _wait_for(pred, timeout=2.0):
    async with asyncio.timeout(timeout):
        while not pred():
            await asyncio.sleep(0.01)


async def test_query_state_returns_parsed_state(fake):
    client = AscendClient("127.0.0.1", fake.port)
    state = await client.query_state()
    assert state.model == 0xB6
    await client.close()


async def test_unsolicited_push_hits_callback(fake):
    client = AscendClient("127.0.0.1", fake.port)
    seen = []
    client.register_callback(seen.append)
    await client.connect()
    await _wait_for(lambda: fake.writers)
    await fake.push(S_SOLID)  # bare, unwrapped push like the controller sends
    await _wait_for(lambda: seen)
    assert seen[-1].mode == 0x61
    await client.close()


async def test_disconnect_calls_callback_none_then_send_reconnects(fake):
    client = AscendClient("127.0.0.1", fake.port)
    seen = []
    client.register_callback(seen.append)
    await client.connect()
    port = fake.port
    await fake.stop()
    await _wait_for(lambda: None in seen)
    assert client.connected is False
    fake2 = FakeController()
    await fake2.start(port)
    await client.send(cmd_power(True))
    await _wait_for(lambda: fake2.received)
    assert fake2.received == [b"\x71\x23"]
    await client.close()
    await fake2.stop()


async def test_send_wraps_with_incrementing_seq(fake):
    client = AscendClient("127.0.0.1", fake.port)
    await client.send(cmd_power(True))
    await client.send(cmd_power(False))
    await _wait_for(lambda: len(fake.received) == 2)
    frames = b"".join(fake.raw)
    first, second = frames[:13], frames[13:26]
    assert first[:7] == second[:7] == bytes.fromhex("b0b1b2b3000102")
    assert (second[7] - first[7]) & 0xFF == 1
    await client.close()


async def test_discover_filters_firmware():
    replies = [
        b"10.0.0.5,8CE807000001,AK001-ZJ21413,abc",
        b"10.0.0.6,B4E842E10588,AK001-ZJ2147",
        b"10.0.0.7,8CE807000003,AK001-ZJ21414",  # newer Ascend firmware revision
    ]

    class Responder(asyncio.DatagramProtocol):
        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, addr):
            if data == b"HF-A11ASSISTHREAD":
                for r in replies:
                    self.transport.sendto(r, addr)

    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(Responder, local_addr=("127.0.0.1", 0))
    port = transport.get_extra_info("sockname")[1]
    try:
        found = await discover(timeout=0.5, address="127.0.0.1", port=port)
    finally:
        transport.close()
    assert sorted((d.ip, d.mac, d.firmware) for d in found) == [
        ("10.0.0.5", "8CE807000001", "AK001-ZJ21413"),
        ("10.0.0.7", "8CE807000003", "AK001-ZJ21414"),
    ]


async def test_unsubscribe_after_close_is_safe():
    client = AscendClient("127.0.0.1", 1)
    unsub = client.register_callback(lambda s: None)
    await client.close()
    unsub()
    unsub()


async def test_query_timeout_resets_connection(socket_enabled):
    """Review #1: a silent (half-open) socket must be dropped so the next poll reconnects."""
    accepted = []

    async def handle(reader, writer):
        accepted.append(writer)
        await reader.read(1024)  # swallow, never answer

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = AscendClient("127.0.0.1", port)
    with pytest.raises(TimeoutError):
        await client.query_state(timeout=0.2)
    assert client.connected is False
    with pytest.raises(TimeoutError):
        await client.query_state(timeout=0.2)
    await _wait_for(lambda: len(accepted) == 2)
    await client.close()
    server.close()


async def test_raising_callback_does_not_stop_dispatch(fake):
    """Review #10: one bad listener must not kill the read loop."""
    client = AscendClient("127.0.0.1", fake.port)
    seen = []

    def bad(_state):
        raise RuntimeError("boom")

    client.register_callback(bad)
    client.register_callback(seen.append)
    await client.connect()
    await _wait_for(lambda: fake.writers)
    await fake.push(S1)
    await fake.push(S_SOLID)
    await _wait_for(lambda: len(seen) >= 2)
    assert client.connected
    await client.close()


async def test_no_connection_after_close(fake):
    """Review #12: a client closed during unload must not open a new socket."""
    client = AscendClient("127.0.0.1", fake.port)
    await client.close()
    with pytest.raises(ConnectionError):
        await client.connect()
    assert fake.writers == []
