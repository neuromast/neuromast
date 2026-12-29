"""Exclusive access to a POSIX terminal shared by the board and conformance drivers."""

import fcntl
import os
import stat
import termios
import tty
from collections.abc import Generator
from contextlib import contextmanager


@contextmanager
def open_serial(address: str) -> Generator[int]:
    """Own one POSIX terminal exclusively and put it into raw mode."""
    fd = os.open(address, os.O_NOCTTY | os.O_NONBLOCK | os.O_RDWR)
    try:
        if not stat.S_ISCHR(os.fstat(fd).st_mode) or not os.isatty(fd):
            raise ValueError("serial target must be a terminal character device")
        fcntl.ioctl(fd, termios.TIOCEXCL)
        previous = termios.tcgetattr(fd)
        try:
            tty.setraw(fd, termios.TCSANOW)
            yield fd
        finally:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, previous)
            finally:
                fcntl.ioctl(fd, termios.TIOCNXCL)
    finally:
        os.close(fd)
