"""Small Minecraft RCON client with no third-party dependency.

The protocol is the standard Valve/Source RCON packet format used by Paper:
little-endian int32 length, request id and type, a NUL-terminated UTF-8 body,
and a second NUL byte. Authentication is type 3 and commands are type 2.

The agent path uses the server's cluster-only RCON Service through a kubectl
port-forward. The password is read by the caller from the environment and is
never printed or logged here.

The backup chart carries a chart-local copy of the same protocol in
`cluster/helm/backup/files/rcon_hook.py`, because Helm can only read files
inside the chart; change the two together when the packet handling moves.
"""

from __future__ import annotations

import socket
import struct
import time


class RconError(RuntimeError):
    """The RCON server refused authentication or returned an invalid packet."""


class RconClient:
    def __init__(self, host: str, port: int, password: str, timeout: float = 10.0):
        if not password:
            raise RconError("an RCON password is required")
        self.host = host
        self.port = int(port)
        self.password = password
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._next_id = 1

    def __enter__(self):
        return self.connect()

    def __exit__(self, *_exc):
        self.close()

    def connect(self) -> "RconClient":
        if self._sock is not None:
            return self
        try:
            self._sock = socket.create_connection((self.host, self.port), self.timeout)
            self._sock.settimeout(self.timeout)
        except OSError as exc:
            raise RconError(
                f"cannot reach Minecraft RCON at {self.host}:{self.port}: {exc}"
            ) from exc
        try:
            auth_id = self._new_id()
            self._send(auth_id, 3, self.password)
            while True:
                request_id, packet_type, _body = self._recv()
                if packet_type == 2:
                    if request_id == -1 or request_id != auth_id:
                        raise RconError("Minecraft RCON authentication failed")
                    break
        except Exception:
            self.close()
            raise
        return self

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def command(self, command: str) -> str:
        if self._sock is None:
            self.connect()
        command_id = self._new_id()
        sentinel_id = self._new_id()
        self._send(command_id, 2, command)
        # A second response-value packet acts as a sentinel for multi-packet
        # responses; Paper sends one or more packets with command_id and then
        # the empty packet carrying sentinel_id.
        self._send(sentinel_id, 0, "")
        chunks: list[str] = []
        while True:
            request_id, packet_type, body = self._recv()
            if request_id == sentinel_id:
                break
            if request_id == command_id and packet_type == 0:
                chunks.append(body)
        return "".join(chunks)

    def _new_id(self) -> int:
        value = self._next_id
        self._next_id += 1
        return value

    def _send(self, request_id: int, packet_type: int, body: str) -> None:
        assert self._sock is not None
        payload = (
            struct.pack("<ii", request_id, packet_type)
            + body.encode("utf-8")
            + b"\x00\x00"
        )
        self._sock.sendall(struct.pack("<i", len(payload)) + payload)

    def _recv(self) -> tuple[int, int, str]:
        assert self._sock is not None
        raw_len = self._recv_exact(4)
        length = struct.unpack("<i", raw_len)[0]
        if length < 10 or length > 4 * 1024 * 1024:
            raise RconError(f"invalid RCON packet length {length}")
        payload = self._recv_exact(length)
        request_id, packet_type = struct.unpack("<ii", payload[:8])
        body_bytes = payload[8:-2]
        return request_id, packet_type, body_bytes.decode("utf-8", errors="replace")

    def _recv_exact(self, size: int) -> bytes:
        assert self._sock is not None
        chunks = bytearray()
        while len(chunks) < size:
            try:
                chunk = self._sock.recv(size - len(chunks))
            except socket.timeout as exc:
                raise RconError(
                    f"timed out waiting for RCON response from {self.host}:{self.port}"
                ) from exc
            except OSError as exc:
                raise RconError(f"RCON connection failed: {exc}") from exc
            if not chunk:
                raise RconError("RCON connection closed before a complete response")
            chunks.extend(chunk)
        return bytes(chunks)


def send_command(
    host: str, port: int, password: str, command: str, timeout: float = 10.0
) -> str:
    with RconClient(host, port, password, timeout=timeout) as client:
        return client.command(command)
