"""Tests for the backup chart's Minecraft RCON snapshot guard.

The guard turns automatic saving off, flushes the world, runs the snapshot and always turns
saving back on. These tests use a local fake RCON socket and a fake restic return code, so
they never touch the cluster and still exercise the happy path and both failure paths.
"""

import importlib.util
import os
import pathlib
import socket
import struct
import sys
import threading
import types
import unittest
from unittest import mock

FILES = pathlib.Path(__file__).resolve().parents[2] / "cluster/helm/backup/files"
if str(FILES) not in sys.path:
    sys.path.insert(0, str(FILES))


def load(name):
    spec = importlib.util.spec_from_file_location(name, FILES / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pack_packet(request_id, packet_type, body):
    payload = struct.pack("<ii", request_id, packet_type) + body.encode("utf-8") + b"\x00\x00"
    return struct.pack("<i", len(payload)) + payload


def read_packet(conn):
    raw_len = conn.recv(4)
    if not raw_len:
        return None
    while len(raw_len) < 4:
        raw_len += conn.recv(4 - len(raw_len))
    length = struct.unpack("<i", raw_len)[0]
    data = b""
    while len(data) < length:
        chunk = conn.recv(length - len(data))
        if not chunk:
            break
        data += chunk
    if len(data) < 10:
        return None
    request_id, packet_type = struct.unpack("<ii", data[:8])
    body = data[8:-2].decode("utf-8")
    return request_id, packet_type, body


class FakeRconServer:
    """Sequential RCON server: one connection per command sequence, like Paper."""

    def __init__(self, password, responses, close_on=(), auth_fail=False):
        self.password = password
        self.responses = responses
        self.close_on = set(close_on)
        self.auth_fail = auth_fail
        self.commands = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self.serve, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self._stop.set()
        self.thread.join(timeout=5)
        self.sock.close()
        if self.error:
            raise self.error

    def serve(self):
        try:
            while not self._stop.is_set():
                try:
                    conn, _ = self.sock.accept()
                except socket.timeout:
                    continue
                with conn:
                    self.handle(conn)
        except Exception as exc:  # pragma: no cover - surfaced by __exit__
            self.error = exc

    def handle(self, conn):
        auth = read_packet(conn)
        if auth is None:
            return
        request_id, packet_type, body = auth
        if packet_type != 3 or self.auth_fail or body != self.password:
            conn.sendall(pack_packet(-1, 2, ""))
            return
        conn.sendall(pack_packet(request_id, 2, ""))
        while True:
            request = read_packet(conn)
            sentinel = read_packet(conn)
            if request is None or sentinel is None:
                return
            command_id, command_type, command = request
            sentinel_id, sentinel_type, _ = sentinel
            if command_type != 2 or sentinel_type != 0:
                return
            self.commands.append(command)
            if command in self.close_on:
                return
            for chunk in self.responses.get(command, [""]):
                conn.sendall(pack_packet(command_id, 0, chunk))
            conn.sendall(pack_packet(sentinel_id, 0, ""))


class RconHookTests(unittest.TestCase):
    def test_happy_path_disables_flushes_and_reenables(self):
        hook = load("rcon_hook")
        responses = {
            "save-off": ["Automatic saving is now disabled"],
            "save-all flush": ["Saved the game"],
            "save-on": ["Automatic saving is now enabled"],
        }
        with FakeRconServer("secret", responses) as server:
            guard = hook.RconHook("127.0.0.1", server.port, "secret", timeout=3)
            guard.pre()
            guard.post()
            self.assertEqual(server.commands, ["save-off", "save-all flush", "save-on"])

    def test_flush_failure_raises_so_the_caller_can_reenable_saves(self):
        hook = load("rcon_hook")
        responses = {
            "save-off": ["Automatic saving is now disabled"],
            "save-all flush": ["Unknown or incomplete command"],
        }
        with FakeRconServer("secret", responses) as server:
            guard = hook.RconHook("127.0.0.1", server.port, "secret", timeout=3)
            with self.assertRaisesRegex(hook.RconError, "save-all flush"):
                guard.pre()

    def test_wrong_password_is_rejected_before_any_save_command(self):
        hook = load("rcon_hook")
        with FakeRconServer("secret", {}, auth_fail=True) as server:
            guard = hook.RconHook("127.0.0.1", server.port, "wrong", timeout=3)
            with self.assertRaisesRegex(hook.RconError, "authentication"):
                guard.pre()
            self.assertEqual(server.commands, [])

    def test_pre_dry_run_names_the_two_commands(self):
        hook = load("rcon_hook")
        self.assertEqual(hook.pre_commands(), ["save-off", "save-all flush"])
        self.assertEqual(hook.post_commands(), ["save-on"])
        import subprocess
        result = subprocess.run(
            [sys.executable, str(FILES / "rcon_hook.py"), "pre", "--dry-run"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["save-off", "save-all flush"])

    def test_cli_pre_failure_re_enables_saves_before_exiting_nonzero(self):
        responses = {
            "save-off": ["Automatic saving is now disabled"],
            "save-all flush": ["Unknown or incomplete command"],
            "save-on": ["Automatic saving is now enabled"],
        }
        import subprocess
        with FakeRconServer("secret", responses) as server:
            env = dict(os.environ)
            env.update({
                "SNAPSHOT_RCON_HOST": "127.0.0.1",
                "SNAPSHOT_RCON_PORT": str(server.port),
                "SNAPSHOT_RCON_PASSWORD": "secret",
            })
            result = subprocess.run(
                [sys.executable, str(FILES / "rcon_hook.py"), "pre"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(server.commands, ["save-off", "save-all flush", "save-on"])
            self.assertIn("save-all flush", result.stderr)


class BackupNodeTests(unittest.TestCase):
    def setUp(self):
        # A fresh module per test keeps the import of prepare.py and rcon_hook.py simple.
        if "backup_node" in sys.modules:
            del sys.modules["backup_node"]
        self.node = load("backup-node")

    def env(self, server, password="secret", **extra):
        env = dict(os.environ)
        env.update({
            "RESTIC_REPOSITORY": "s3:https://example.test/bucket/nodes-streaming",
            "RESTIC_PASSWORD": "restic-secret",
            "STREAM": "nodes-streaming",
            "NODE": "streaming",
            "SNAPSHOT_RCON_HOST": "127.0.0.1",
            "SNAPSHOT_RCON_PORT": str(server.port),
            "SNAPSHOT_RCON_PASSWORD": password,
        })
        env.update(extra)
        return env

    def run_node(self, env, prepare_rc=0, restic_rc=0):
        prepared = []
        restic_calls = []

        def fake_prepare(args):
            prepared.append(args)
            return prepare_rc

        def fake_run(cmd, check=False):
            restic_calls.append(cmd)
            return types.SimpleNamespace(returncode=restic_rc)

        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(self.node.prepare, "main", side_effect=fake_prepare), \
                mock.patch.object(self.node.subprocess, "run", side_effect=fake_run):
            rc = self.node.main(["--rows", "/tmp/rows.json", "--staging", "/tmp/staging"])
        return rc, prepared, restic_calls

    def test_success_keeps_saves_off_across_prepare_and_restic_then_turns_them_on(self):
        responses = {
            "save-off": ["Automatic saving is now disabled"],
            "save-all flush": ["Saved the game"],
            "save-on": ["Automatic saving is now enabled"],
        }
        with FakeRconServer("secret", responses) as server:
            rc, prepared, restic = self.run_node(self.env(server))
            self.assertEqual(rc, 0)
            self.assertEqual(len(prepared), 1)
            self.assertEqual(len(restic), 1)
            self.assertIn("backup", restic[0])
            self.assertIn("/tmp/staging/exclude.txt", restic[0])
            self.assertIn("/tmp/staging/restic-paths.txt", restic[0])
            self.assertEqual(server.commands, ["save-off", "save-all flush", "save-on"])

    def test_flush_failure_skips_prepare_and_restic_and_still_requests_save_on(self):
        responses = {
            "save-off": ["Automatic saving is now disabled"],
            "save-all flush": ["Unknown or incomplete command"],
            "save-on": ["Automatic saving is now enabled"],
        }
        with FakeRconServer("secret", responses) as server:
            rc, prepared, restic = self.run_node(self.env(server))
            self.assertNotEqual(rc, 0)
            self.assertEqual(prepared, [])
            self.assertEqual(restic, [])
            self.assertEqual(server.commands, ["save-off", "save-all flush", "save-on"])

    def test_restic_failure_still_turns_saves_back_on(self):
        responses = {
            "save-off": ["Automatic saving is now disabled"],
            "save-all flush": ["Saved the game"],
            "save-on": ["Automatic saving is now enabled"],
        }
        with FakeRconServer("secret", responses) as server:
            rc, _, _ = self.run_node(self.env(server), restic_rc=1)
            self.assertEqual(rc, 1)
            self.assertEqual(server.commands, ["save-off", "save-all flush", "save-on"])

    def test_save_on_failure_fails_the_job_even_when_restic_succeeded(self):
        responses = {
            "save-off": ["Automatic saving is now disabled"],
            "save-all flush": ["Saved the game"],
            "save-on": [""],
        }
        with FakeRconServer("secret", responses) as server:
            rc, _, _ = self.run_node(self.env(server))
            self.assertNotEqual(rc, 0)
            self.assertEqual(server.commands, ["save-off", "save-all flush", "save-on"])

    def test_no_rcon_config_leaves_the_node_job_unchanged(self):
        env = dict(os.environ)
        env.update({
            "RESTIC_REPOSITORY": "s3:https://example.test/bucket/nodes-nuc0",
            "RESTIC_PASSWORD": "restic-secret",
            "STREAM": "nodes-nuc0",
            "NODE": "nuc0",
        })
        for key in ("SNAPSHOT_RCON_HOST", "SNAPSHOT_RCON_PORT", "SNAPSHOT_RCON_PASSWORD"):
            env.pop(key, None)
        rc, prepared, restic = self.run_node(env)
        self.assertEqual(rc, 0)
        self.assertEqual(len(prepared), 1)
        self.assertEqual(len(restic), 1)


if __name__ == "__main__":
    unittest.main()
