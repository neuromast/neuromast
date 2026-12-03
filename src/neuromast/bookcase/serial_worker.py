"""Own one serial terminal and relay frames to the local read-only driver host."""

import os
import select
import sys
import termios
import time

from neuromast.conformance.transport import TIMEOUT_S, Target, open_serial
from neuromast.gateway.driver_host import RX


def relay(fd: int) -> None:
    """Relay bytes without handling keys, interpreting records or logging wire traffic."""
    stdin = sys.stdin.fileno()
    while True:
        ready, _, _ = select.select([stdin, fd], [], [])
        if stdin in ready:
            request = os.read(stdin, RX)
            if not request:
                return
            end = time.monotonic() + TIMEOUT_S
            while request:
                if not select.select([], [fd], [], max(0, end - time.monotonic()))[1]:
                    raise TimeoutError("serial port did not accept the request")
                try:
                    request = request[os.write(fd, request) :]
                except BlockingIOError:
                    continue
        if fd in ready:
            try:
                reply = os.read(fd, RX)
            except BlockingIOError:
                continue
            if not reply:
                raise ConnectionError("serial port disconnected")
            sys.stdout.buffer.write(reply)
            sys.stdout.buffer.flush()


def main() -> None:
    address = Target.parse(f"serial:{sys.argv[1]}").address
    try:
        with open_serial(address) as fd:
            relay(fd)
    except (OSError, ValueError, termios.error) as error:
        # The driver host sees EOF and records the observation gap under the installed identity.
        print(f"neuromast serial worker: {error}. Check the serial connection.", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
