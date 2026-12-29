"""The simulator owns its private authority process. External authorities are independent."""

import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from neuromast.gateway.admission import ChildProcess, UnixSocket
from tests.child_witness import witnessed


def test_parent_close_reaps_its_child_and_keeps_a_provided_directory(tmp_path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="nm-", dir="/tmp") as directory:
        rpc = Path(directory) / "rpc"
        child = ChildProcess(tmp_path / "authority.db", rpc)
        try:
            assert child.call({"op": "hello"})["pid"] == child.process.pid
        finally:
            child.close()
        child.close()
        assert child.process.returncode == 0
        assert child.process.stdin and child.process.stdin.closed
        assert not rpc.exists() and rpc.parent.is_dir()


def test_an_independent_authority_does_not_follow_stdin(tmp_path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="nm-", dir="/tmp") as directory:
        rpc = Path(directory) / "rpc"
        command = [
            sys.executable,
            "-m",
            "neuromast.gateway.authority",
            "--db",
            str(tmp_path / "authority.db"),
            "--socket",
            str(rpc),
            "--gateway-uid",
            str(os.geteuid()),
        ]
        client = UnixSocket(rpc, os.geteuid())
        with subprocess.Popen(command, stdin=subprocess.PIPE) as service:
            try:
                deadline = time.monotonic() + 15
                while not rpc.is_socket():
                    assert service.poll() is None and time.monotonic() < deadline
                    time.sleep(0.02)
                assert client.call({"op": "hello"})["pid"] == service.pid
                assert service.stdin is not None
                service.stdin.close()
                assert client.call({"op": "hello"})["pid"] == service.pid
            finally:
                service.terminate()
                service.wait(timeout=5)
        assert service.returncode == 0 and not rpc.exists()


@pytest.mark.skipif(sys.platform != "linux", reason="isolated subreaper witness needs Linux")
def test_private_authority_exits_after_its_gateway_is_killed(tmp_path: Path) -> None:
    parent = """
import os, signal, sys
from pathlib import Path
from neuromast.gateway.admission import ChildProcess
child = ChildProcess(Path(sys.argv[1]))
assert child.call({"op": "hello"})["pid"] == child.process.pid
print(child.path, flush=True)
os.kill(os.getpid(), signal.SIGKILL)
"""
    result = witnessed(
        parent, str(tmp_path / "authority.db"), adopted=1, parent_exit=-signal.SIGKILL
    )
    rpc = Path(result.strip())
    assert rpc.name == "rpc"
    assert not rpc.exists() and not rpc.parent.exists()


@pytest.mark.skipif(sys.platform != "linux", reason="isolated subreaper witness needs Linux")
def test_simulator_http_shutdown_reaps_both_children(tmp_path: Path) -> None:
    # Uvicorn forwards SIGTERM to its caller after draining. The CLI should
    # return through Local.close() and wait for both children.
    parent = """
import http.client, subprocess, sys
from urllib.parse import urlsplit
command = [sys.executable, "-m", "neuromast.cli", "serve",
           "--sim", "--home", sys.argv[1], "--http", "127.0.0.1:0"]
with subprocess.Popen(command, stderr=subprocess.PIPE, text=True) as gateway:
    try:
        for line in gateway.stderr:
            if "Streamable HTTP on " in line:
                url = urlsplit(line.rsplit(" ",1)[1].strip())
                break
        else:
            raise AssertionError("the simulator did not start")
        connection = http.client.HTTPConnection("127.0.0.1", url.port, timeout=5)
        try:
            connection.request("GET", "/mcp")
            with connection.getresponse() as response:
                assert response.status == 401
        finally:
            connection.close()
        gateway.terminate()
        assert gateway.wait(timeout=15) == 0, gateway.stderr.read()
    finally:
        if gateway.poll() is None:
            gateway.kill()
            gateway.wait(timeout=5)
"""
    witnessed(parent, str(tmp_path / "sim"), adopted=0)


@pytest.mark.skipif(sys.platform != "linux", reason="isolated subreaper witness needs Linux")
def test_simulator_stdio_sigterm_reaps_children_with_client_input_still_open(
    tmp_path: Path,
) -> None:
    parent = """
import json, select, subprocess, sys
command = [sys.executable, "-m", "neuromast.cli", "serve",
           "--sim", "--home", sys.argv[1], "--no-channel"]
with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as gateway:
    try:
        request = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "clientInfo": {"name": "nm-child-test", "version": "1"}}}
        print(json.dumps(request), file=gateway.stdin, flush=True)
        assert select.select([gateway.stdout], [], [], 22)[0], "no MCP response"
        reply = json.loads(gateway.stdout.readline())
        assert reply["id"] == 1 and "result" in reply, reply
        gateway.terminate()
        assert gateway.wait(timeout=10) == 0
    finally:
        if gateway.poll() is None:
            gateway.kill()
            gateway.wait(timeout=5)
"""
    witnessed(parent, str(tmp_path / "sim"), adopted=0)
