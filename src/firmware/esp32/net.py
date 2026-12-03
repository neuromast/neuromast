"""Run the ESP32 firmware loop over one connected socket."""

import json
import os
import select

from firmware.esp32.boards import LightBoard, RoomSensor
from firmware.esp32.main import READ_CHUNK, BoardClock, FileStorage, Firmware
from neuromast.node.core import Node

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable
    from socket import socket as Socket

    from firmware.esp32._types import Build, Esp32, Machine, Manifest, Ticks, Watchdog


class LinkLost(OSError):
    """The byte stream can no longer service the firmware loop."""


class SocketStream:
    """Present bounded nonblocking input and output to the existing Firmware loop."""

    def __init__(self, connection: "Socket") -> None:
        self._socket = connection
        self._socket.setblocking(False)
        self._poll = select.poll()
        self._poll.register(connection, select.POLLIN)
        self._pending = b""

    def ready(self) -> bool:
        if self._pending:
            return True
        if not self._poll.poll(0):
            return False
        try:
            self._pending = self._socket.recv(READ_CHUNK)
        except OSError as error:
            raise LinkLost("TCP receive failed") from error
        if not self._pending:
            raise LinkLost("TCP peer closed the stream")
        return True

    def read(self, count: int) -> bytes:
        data, self._pending = self._pending[:count], self._pending[count:]
        return data

    def write(self, data: bytes) -> int:
        try:
            count = self._socket.send(data)
        except OSError as error:
            raise LinkLost("TCP send failed") from error
        if not count:
            raise LinkLost("TCP peer stopped accepting bytes")
        return count

    def close(self) -> None:
        self._socket.close()


class SocketLoop:
    """Service a serial-paired node until the stream or Wi-Fi is lost."""

    def __init__(
        self,
        connection: "Socket",
        node: Node,
        board: "LightBoard | RoomSensor",
        clock: "Callable[[], int]",
        wifi_connected: "Callable[[], bool]",
        *,
        periods: "dict[int, list[str]] | None" = None,
        watchdog: "Watchdog | None" = None,
    ) -> None:
        self._board = board
        self._node = node
        self._wifi_connected = wifi_connected
        self._stream = SocketStream(connection)
        self._closed = False
        try:
            self._check_link()
            self._firmware = Firmware(
                node,
                board,
                clock,
                self._stream,
                self._stream,
                self._ready,
                periods=periods,
                watchdog=watchdog,
            )
        except BaseException:
            self.close()
            raise

    def _check_link(self) -> None:
        if self._node.s is None:
            raise LinkLost("pair the node over serial before opening TCP")
        if not self._wifi_connected():
            raise LinkLost("Wi-Fi link is down")

    def _ready(self) -> bool:
        # Firmware handles local controls before it receives. A local wipe closes
        # this stream before any untagged pair could reach the serial decoder.
        self._check_link()
        return self._stream.ready()

    def step(self) -> bool:
        """Run one loop iteration, or return false once the link is closed."""
        if self._closed:
            return False
        try:
            self._check_link()
            self._firmware.step()
        except LinkLost:
            self.close()
            return False
        except BaseException:
            self.close()
            raise
        return True

    def close(self) -> None:
        """Trip outputs, cancel admissions and discard the disconnected wire session."""
        if self._closed:
            return
        self._closed = True
        try:
            if isinstance(self._board, LightBoard):
                self._board.trip()
            self._node.session = self._node.pending = None
            self._node.adm.clear()
            if self._node.outs:
                self._node.local_stop("all", True)
            # Invalidate any partial frame before supplying its line delimiter.
            self._node.feed(b"\x00\n")
        finally:
            self._stream.close()


def run(connection: "Socket", wifi_connected: "Callable[[], bool]", root: str = "") -> None:
    """Run the paired room sensor on a socket supplied by the owner."""
    loop = None
    try:
        with open(root + "/esp32-build.json") as source:
            build: Build = json.load(source)
        if build["board"] != "room-sensor":
            raise ValueError("TCP firmware supports the read-only room-sensor profile")
        with open(root + "/manifest.json", "rb") as source:
            manifest = source.read()
        described: Manifest = json.loads(manifest)
        if described.get("actions"):
            raise ValueError("the TCP room-sensor manifest must be read-only")
        machine: Machine = __import__("machine")
        esp32: Esp32 = __import__("esp32")
        time: Ticks = __import__("time")
        board = RoomSensor(machine, esp32)
        clock = BoardClock(time)
        storage = FileStorage(root + "/esp32-room-sensor-state.json", False)
        node = Node(manifest, build["fw"], board, clock, storage, os.urandom)
        periods: dict[int, list[str]] = {}
        for name, capability in described.get("properties", {}).items():
            period_ms = int(capability["nm:fresh"]["period_s"] * 1000)
            periods.setdefault(period_ms, []).append(name)
        loop = SocketLoop(connection, node, board, clock, wifi_connected, periods=periods)
        while loop.step():
            time.sleep_ms(1)
    finally:
        if loop is None:
            connection.close()
        else:
            loop.close()
