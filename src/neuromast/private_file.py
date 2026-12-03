"""Read owner-only files through a checked descriptor."""

import errno
import os
import shlex
import stat


def private_opener(path: str, flags: int) -> int:
    """An ``open`` opener for regular, private files owned by the effective UID."""
    try:
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise PermissionError(
                f"replace the symlink {path} with a private regular file"
            ) from None
        raise

    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise PermissionError(f"{path} must be a regular file")
        if info.st_uid != os.geteuid():
            raise PermissionError(
                f"{path} must be owned by the current account; replace it with a private copy"
            )
        if info.st_mode & 0o077:
            raise PermissionError(f"{path} must be owner-only; run chmod 600 {shlex.quote(path)}")
    except BaseException:
        os.close(fd)
        raise
    return fd
