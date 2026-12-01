"""Async TCP client and UDP discovery for the Ascend controller."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass

from .protocol import AscendState, FrameBuffer, cmd_state_query, parse_state, wrap

_LOGGER = logging.getLogger(__name__)

PORT = 5577
DISCOVERY_PORT = 48899
DISCOVERY_MSG = b"HF-A11ASSISTHREAD"
FIRMWARE_PREFIX = "AK001-ZJ2141"  # Ascend family (AK001-ZJ21413, later revisions)
CONNECT_TIMEOUT = 5.0

StateCallback = Callable[[AscendState | None], None]


class AscendClient:
    """One persistent connection to a controller. Push-driven state."""

    def __init__(self, host: str, port: int = PORT) -> None:
        self.host = host
        self.port = port
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task | None = None
        self._callbacks: list[StateCallback] = []
        self._waiters: list[asyncio.Future[AscendState]] = []
        self._seq = 0
        self._lock = asyncio.Lock()
        self._closed = False

    @property
    def connected(self) -> bool:
        return (
            self._writer is not None
            and not self._writer.is_closing()
            and self._read_task is not None
            and not self._read_task.done()
        )

    def register_callback(self, cb: StateCallback) -> Callable[[], None]:
        self._callbacks.append(cb)

        def _unsub() -> None:
            if cb in self._callbacks:
                self._callbacks.remove(cb)

        return _unsub

    async def connect(self) -> None:
        if self._closed:
            raise ConnectionError(f"{self.host}: client is closed")
        if self.connected:
            return
        await self._teardown()
        async with asyncio.timeout(CONNECT_TIMEOUT):
            reader, writer = await asyncio.open_connection(self.host, self.port)
        if self._closed:  # closed (e.g. entry unloaded) while we were connecting
            writer.close()
            raise ConnectionError(f"{self.host}: client is closed")
        self._reader, self._writer = reader, writer
        self._read_task = asyncio.create_task(self._read_loop(reader))

    async def _read_loop(self, reader: asyncio.StreamReader) -> None:
        fb = FrameBuffer()
        try:
            while data := await reader.read(1024):
                for inner in fb.feed(data):
                    state = parse_state(inner)
                    if state is not None:
                        self._dispatch(state)
        except (OSError, asyncio.IncompleteReadError) as err:
            _LOGGER.debug("%s: read error %s", self.host, err)
        if self._writer is not None:
            self._writer.close()
        self._dispatch(None)

    def _dispatch(self, state: AscendState | None) -> None:
        if state is not None:
            waiters, self._waiters = self._waiters, []
            for fut in waiters:
                if not fut.done():
                    fut.set_result(state)
        for cb in list(self._callbacks):
            try:
                cb(state)
            except Exception:  # a bad listener must not kill the read loop
                _LOGGER.exception("%s: state callback failed", self.host)

    async def send(self, inner: bytes) -> None:
        """Send one command; reconnect and retry once if the link is down."""
        async with self._lock:
            for attempt in (1, 2):
                try:
                    await self.connect()
                    assert self._writer is not None
                    self._seq = (self._seq + 1) & 0xFF
                    self._writer.write(wrap(inner, self._seq))
                    await self._writer.drain()
                    return
                except (OSError, ConnectionError):
                    await self._teardown()
                    if attempt == 2:
                        raise

    async def query_state(self, timeout: float = 3.0) -> AscendState:
        fut: asyncio.Future[AscendState] = asyncio.get_running_loop().create_future()
        self._waiters.append(fut)
        try:
            await self.send(cmd_state_query())
            try:
                async with asyncio.timeout(timeout):
                    return await fut
            except TimeoutError:
                # No answer: treat the socket as half-open so the next call reconnects.
                async with self._lock:
                    await self._teardown()
                raise
        finally:
            if fut in self._waiters:
                self._waiters.remove(fut)

    async def _teardown(self) -> None:
        task, self._read_task = self._read_task, None
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def close(self) -> None:
        self._closed = True
        self._callbacks.clear()
        await self._teardown()


@dataclass(frozen=True)
class Discovered:
    ip: str
    mac: str
    firmware: str


async def discover(
    timeout: float = 3.0, address: str = "255.255.255.255", port: int = DISCOVERY_PORT
) -> list[Discovered]:
    """Broadcast the Zengge discovery probe; return Ascend controllers only."""
    found: dict[str, Discovered] = {}

    class _Proto(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr) -> None:
            parts = data.decode(errors="ignore").split(",")
            if len(parts) >= 3 and parts[2].startswith(FIRMWARE_PREFIX):
                found[parts[1]] = Discovered(parts[0], parts[1], parts[2])

    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        _Proto, local_addr=("0.0.0.0", 0), allow_broadcast=True
    )
    try:
        transport.sendto(DISCOVERY_MSG, (address, port))
        await asyncio.sleep(timeout)
    finally:
        transport.close()
    return list(found.values())
