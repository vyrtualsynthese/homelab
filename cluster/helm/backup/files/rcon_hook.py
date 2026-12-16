#!/usr/bin/env python3
"""Tiny Minecraft RCON hook for the backup job: stop saving, flush, then resume saving.

The backup chart runs this before staging and restic on a node whose values name an RCON
endpoint. It uses the standard Valve/Source RCON packet shape that Paper serves, with no
third-party dependency. The password is read from the environment and is never printed.
This is a chart-local copy of the protocol in `hack/minecraft_rcon.py`; Helm reads only files
inside the chart, so the two cannot share a module and must be changed together.

Failure rule: the caller always tries ``save-on`` in a finally block after ``pre`` has been
attempted. ``pre`` itself raises if ``save-off`` or the flushed ``save-all`` did not answer as
Paper does; ``post`` raises if ``save-on`` gets no real reply, so a job cannot report success
while saving is still off.
"""

from __future__ import annotations

import argparse
import os
import socket
import struct
import sys
from collections.abc import Mapping


class RconError(RuntimeError):
    """The RCON server refused authentication, closed, or answered unexpectedly."""


def pre_commands() -> list[str]:
    return ["save-off", "save-all flush"]


def post_commands() -> list[str]:
    return ["save-on"]


class RconHook:
    def __init__(self, host: str, port: int, password: str, timeout: float = 10.0):
        if not host:
            raise RconError("an RCON host is required")
        if not password:
            raise RconError("an RCON password is required")
        self.host = host
        self.port = int(port)
        self.password = password
        self.timeout = timeout

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "RconHook | None":
        if env is None:
            env = os.environ
        host = (env.get("SNAPSHOT_RCON_HOST") or "").strip()
        raw_port = (env.get("SNAPSHOT_RCON_PORT") or "").strip()
        password = env.get("SNAPSHOT_RCON_PASSWORD") or ""
        if not any((host, raw_port, password)):
            return None
        if not all((host, raw_port, password)):
            raise RconError(
                "incomplete RCON snapshot configuration: SNAPSHOT_RCON_HOST, "
                "SNAPSHOT_RCON_PORT and SNAPSHOT_RCON_PASSWORD are all required"
            )
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise RconError(f"SNAPSHOT_RCON_PORT is not a number: {raw_port!r}") from exc
        if not 1 <= port <= 65535:
            raise RconError(f"SNAPSHOT_RCON_PORT is out of range: {port}")
        return cls(host, port, password)

    def pre(self) -> None:
        """Disable saving and flush the world to disk."""
        with self._connect() as client:
            off = client.command("save-off")
            if not off or off.lower().startswith("unknown"):
                raise RconError(f"save-off did not disable saving: {off!r}")
            saved = client.command("save-all flush")
            if not saved or "saved" not in saved.lower():
                raise RconError(f"save-all flush did not confirm the save: {saved!r}")

    def post(self) -> None:
        """Re-enable saving, failing when the server does not confirm it."""
        with self._connect() as client:
            on = client.command("save-on")
            if not on or on.lower().startswith("unknown"):
                raise RconError(f"save-on did not enable saving: {on!r}")

    def _connect(self) -> "_Client":
        return _Client(self.host, self.port, self.password, self.timeout)


class _Client:
    def __init__(self, host: str, port: int, password: str, timeout: float):
        self.host = host
        self.port = port
        self.password = password
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._next_id = 1

    def __enter__(self) -> "_Client":
        try:
            self._sock = socket.create_connection((self.host, self.port), self.timeout)
            self._sock.settimeout(self.timeout)
        except OSError as exc:
            raise RconError(f"cannot reach Minecraft RCON at {self.host}:{self.port}: {exc}") from exc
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

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def command(self, command: str) -> str:
        if self._sock is None:
            raise RconError("RCON client is not connected")
        command_id = self._new_id()
        sentinel_id = self._new_id()
        self._send(command_id, 2, command)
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
        try:
            self._sock.sendall(struct.pack("<i", len(payload)) + payload)
        except OSError as exc:
            raise RconError(f"RCON send failed: {exc}") from exc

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pre", "post"))
    parser.add_argument("--dry-run", action="store_true", help="print the commands without connecting")
    args = parser.parse_args(argv)
    commands = pre_commands() if args.action == "pre" else post_commands()
    if args.dry_run:
        print("\n".join(commands))
        return 0
    try:
        hook = RconHook.from_env()
        if hook is None:
            raise RconError("SNAPSHOT_RCON_HOST, SNAPSHOT_RCON_PORT and SNAPSHOT_RCON_PASSWORD are unset")
        if args.action == "pre":
            try:
                hook.pre()
            except RconError:
                try:
                    hook.post()
                except RconError as exc:
                    print(f"rcon-hook: save-on failed after snapshot: {exc}", file=sys.stderr)
                raise
        else:
            hook.post()
    except RconError as exc:
        print(f"rcon-hook: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
