"""Exclusive ownership of an output profile by the live backend or its maintenance worker."""

import errno
import os
from contextlib import contextmanager
from pathlib import Path


class OutputProfileInUse(RuntimeError):
    pass


@contextmanager
def hold_output_profile(output_dir: Path):
    root = output_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with hold_file_lock(
        root / ".xwechat-backend.lock",
        conflict="This xwechat output profile already has an active backend.",
    ):
        yield


@contextmanager
def hold_file_lock(path: Path, *, conflict: str, create: bool = True):
    if path.resolve() != path:
        raise RuntimeError("Output ownership lock must not be redirected.")
    # Keep the inode: removing the name would let another process acquire a different lock.
    with path.open("a+b" if create else "r+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise OutputProfileInUse(conflict) from error
            raise
        yield
