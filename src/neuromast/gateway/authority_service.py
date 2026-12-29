"""Launch the authority process and its loopback owner console."""

import argparse
import json
import os
import pwd
import select
import signal
import ssl
import stat
import sys
from contextlib import suppress
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..private_file import private_opener
from .driver_host import launch_plan
from .local_socket import SocketServer
from .times import system_clock

if TYPE_CHECKING:
    from .authority import Service


def _serve_child(server: SocketServer) -> None:
    """Monitor the private pipe alongside the listener, with EOF ahead of new requests."""
    # The pipe never carries data. Readability, including an unexpected write,
    # ends this child. Bound the second readiness wait inside handle_request().
    server.timeout = 0.25
    while 0 not in select.select([0, server.fileno()], [], [])[0]:
        server.handle_request()


def run(service_type: type["Service"]) -> None:
    """Serve authenticated local requests, and the console if a port is given."""
    parser = argparse.ArgumentParser(prog="neuromast-authority", description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="this service's own records")
    parser.add_argument("--socket", type=Path)
    parser.add_argument(
        "--register-route", type=Path, help="register one local owner route JSON file"
    )
    parser.add_argument(
        "--load-changed",
        metavar="TARGET",
        help="record that the load on an installed output changed, voiding its site (DC-17)",
    )
    parser.add_argument(
        "--override-index",
        metavar="DIGEST",
        help="record the owner's override for one driver.json digest on a stale index (DC-21)",
    )
    parser.add_argument("--gateway-uid", type=int)
    parser.add_argument("--parent-pipe", choices=("temporary", "provided"), help=argparse.SUPPRESS)
    parser.add_argument("--run-as", help="drop launcher privileges to this dedicated OS account")
    parser.add_argument("--agent-uid", type=int, action="append", default=[])
    parser.add_argument("--adapters", type=Path, help="owner-local adapter launch settings")
    parser.add_argument(
        "--catalogue-index", type=Path, help="the driver catalogue index as last fetched"
    )
    parser.add_argument("--console-port", type=int, help="serve the console on localhost")
    parser.add_argument("--console-cert", type=Path, help="console TLS server certificate")
    parser.add_argument("--console-key", type=Path, help="console TLS server private key")
    parser.add_argument("--console-client-ca", type=Path, help="dedicated owner client CA")
    args = parser.parse_args()
    owner_command = any(
        value is not None for value in (args.register_route, args.load_changed, args.override_index)
    )
    if not owner_command and (args.socket is None or args.gateway_uid is None):
        parser.error("serving requires --socket and --gateway-uid")
    if args.parent_pipe is not None and (
        owner_command
        or args.run_as is not None
        or args.gateway_uid != os.geteuid()
        or not stat.S_ISFIFO(os.fstat(0).st_mode)
    ):
        parser.error("a shared-account authority child requires its gateway's private pipe")
    if args.run_as is not None:
        identity = pwd.getpwnam(args.run_as)
        if os.geteuid() != 0 or identity.pw_uid in (0, args.gateway_uid):
            parser.error("--run-as requires a privileged launcher and a dedicated unprivileged UID")
        os.setgroups([])
        os.setgid(identity.pw_gid)
        os.setuid(identity.pw_uid)
    if os.geteuid() in args.agent_uid or args.gateway_uid in args.agent_uid:
        parser.error("agent UIDs must differ from the authority and gateway UIDs")
    isolated = args.gateway_uid != os.geteuid()
    if not owner_command and isolated:
        parent = args.db.parent.stat()
        if (
            0 in (os.geteuid(), args.gateway_uid)
            or parent.st_uid != os.geteuid()
            or parent.st_mode & 0o077
        ):
            parser.error("use an unprivileged authority UID and an owner-only database directory")
    tls = None
    if args.console_port is not None:
        if not isolated or not 1 <= args.console_port <= 65535:
            parser.error("the owner console requires a dedicated account and a valid port")
        if not (args.console_cert and args.console_key and args.console_client_ca):
            parser.error(
                "the owner console requires --console-cert, --console-key and --console-client-ca"
            )
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(args.console_cert, args.console_key)
        tls.load_verify_locations(cafile=str(args.console_client_ca))
        tls.verify_mode = ssl.CERT_REQUIRED
    if args.adapters is not None and not isolated:
        parser.error("output adapters require a dedicated authority account")
    os.umask(0o077)
    service = service_type(args.db, system_clock)
    try:
        if args.register_route is not None:
            service.register_route(json.loads(args.register_route.read_text()))
        if args.load_changed is not None:
            service.change_load(args.load_changed)
        if args.override_index is not None:
            service.override_stale_index(args.override_index)
        if owner_command:
            return
        service.direct_account_isolated = isolated
        service.agent_uids = frozenset(args.agent_uid)
        if args.adapters is not None:
            settings: list[dict[str, Any]] = json.loads(args.adapters.read_text())
            index = (
                json.loads(args.catalogue_index.read_text())
                if args.catalogue_index is not None
                else None
            )
            for item in settings:
                driver: dict[str, Any] = json.loads(Path(item["driver"]).read_text())
                secrets = {
                    k: _vendor_secret(Path(v)) for k, v in item.get("secret_files", {}).items()
                }
                plan = launch_plan(
                    driver,
                    item["thing"],
                    item["values"],
                    secrets,
                    item.get("ops", {}),
                    True,
                    item.get("account"),
                )
                service.start_adapter(
                    plan,
                    Path(item["workdir"]),
                    gateway_uid=args.gateway_uid,
                    programs=item.get("programs"),
                    index=index,
                )
        with SocketServer(args.socket, args.gateway_uid, service.handle) as server:
            console_server = None
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            try:
                if tls is not None and args.console_port is not None:
                    console_server = _console(service, args.db, args.console_port, tls)
                if args.parent_pipe is None:
                    server.serve_forever()
                else:
                    _serve_child(server)
            except KeyboardInterrupt:
                pass
            finally:
                if console_server is not None:
                    console_server.shutdown()
                    console_server.server_close()
                args.socket.unlink(missing_ok=True)
                if args.parent_pipe == "temporary":
                    # A killed parent cannot clean its TemporaryDirectory. Never
                    # recursively remove contents or touch a caller's directory.
                    folder = args.socket.parent
                    if folder.parent == Path("/tmp") and folder.name.startswith("nm-"):
                        with suppress(OSError):
                            folder.rmdir()
    finally:
        service.close()


def _vendor_secret(path: Path) -> bytes:
    with open(path, "rb", opener=private_opener) as stream:
        return stream.read()


def _console(service: "Service", db: Path, port: int, tls: ssl.SSLContext) -> ThreadingHTTPServer:
    from .console import Console, serve

    console = Console(service, port)
    service.queue_windows()
    setup_file = db.with_suffix(".console-code")
    setup_file.unlink(missing_ok=True)
    if not console.has_authenticator():
        fd = os.open(setup_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(console.setup_code + "\n")
        print(f"Owner console {console.origin}, setup code in {setup_file}", file=sys.stderr)
    return serve(console, port, tls)
