"""Serialize local project operations across browser sessions and processes.

Advisory OS locks are released on process exit, including crashes. The small
lock file stays on disk: deleting it could let another process lock a different
inode. Not a distributed lock, nor protection against manually editing files.
"""
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
import os
import threading

LOCK_NAME = '.operation.lock'
_local = threading.local()


@contextmanager
def project_guard(project):
    path = Path(project).resolve() / LOCK_NAME
    held = getattr(_local, 'held', None)
    if held is None:
        held = _local.held = set()
    # Some operations call other operations that need the same lock. Allow that within this
    # thread so a nested call does not block itself.
    if path in held:
        yield
        return
    if path.is_symlink():
        raise ValueError('Invalid project lock file.')
    # Use the operating system lock rather than checking whether a file exists. If the program
    # crashes, closing the file releases the lock automatically.
    with path.open('a+b') as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('This conference is busy in another operation. Reopen it after the other operation finishes.') from exc
        held.add(path)
        try:
            yield
        finally:
            held.remove(path)
            # Closing the file releases the OS lock, even if the body raised.


def exclusive(function):
    @wraps(function)
    def wrapped(project, *args, **kwargs):
        with project_guard(project):
            return function(project, *args, **kwargs)
    return wrapped
