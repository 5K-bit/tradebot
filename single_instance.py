"""
Refuse to run a second bot against the same state file.

Nothing stopped two copies of trader.py running at once, and the second one is
not harmless. Both write the state file, so the kill-switch baseline, the
session trade count and the consecutive-loss count end up being whatever the
last writer said: max_trades_per_session of 3 becomes six, and
max_session_drawdown_pct is measured against a baseline the other process has
moved. Both also manage the same open positions, so a stop is moved twice.
A nightly scheduled run makes this likely rather than theoretical, because the
loop never exits on its own.

The lock is keyed on the state file rather than on the program, because a
separate state file is already how this project separates one bot from another
- journal.py refuses outright when the account changes under one.

The operating system holds the lock on an open file handle, so it is released
whenever the process dies, however it dies. A lock file holding a process id
would outlive a crash and need a liveness check, which is the kind of thing
that fails at 22:00 on a Sunday. The file is deliberately left empty: its
existence carries no meaning, only the lock does, so a leftover file from a
previous run is not a problem and must never be treated as one.
"""
import os
from pathlib import Path


class AlreadyRunning(RuntimeError):
    """Another process is already running against this state file."""


def lock_path(state_path) -> Path:
    """The lock that guards one state file."""
    return Path(str(state_path) + ".lock")


def _lock_posix(handle) -> None:
    import fcntl
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _lock_windows(handle) -> None:
    # Locks one byte from the current position, which the caller has set to 0.
    # Locking past the end of an empty file is allowed and is the usual way to
    # do this. The bot only ever runs for real on Windows, but the suite runs
    # on Linux, so the branch is chosen at call time rather than on import.
    import msvcrt
    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)


def locker():
    """The locking function for this platform."""
    return _lock_windows if os.name == "nt" else _lock_posix


class SingleInstance:
    """
    Hold the lock for a state file, or refuse.

    Use it as a context manager. Releasing is best-effort tidiness: the
    guarantee comes from the handle closing, not from the file being removed.
    """

    def __init__(self, state_path):
        self.path = lock_path(state_path)
        self._handle = None

    def acquire(self) -> "SingleInstance":
        parent = self.path.parent
        if str(parent):
            parent.mkdir(parents=True, exist_ok=True)
        # Not a with-block on purpose: the lock lives on this open handle, so
        # closing it here would drop the lock at once. SIM115 asks for a context
        # manager; taking that offer would defeat the whole module.
        handle = open(self.path, "a+")  # noqa: SIM115
        handle.seek(0)
        try:
            locker()(handle)
        except OSError:
            handle.close()
            raise AlreadyRunning(
                f"another Lathe is already running against {self.path.name[:-5]}. "
                f"Stop it before starting another, or point this one at a "
                f"different state.path. Two bots on one account each count "
                f"their own trades, so your per-session limits would not hold.")
        self._handle = handle
        return self

    def release(self) -> None:
        if self._handle is not None:
            self._handle.close()        # the OS drops the lock with the handle
            self._handle = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.release()
        return False
