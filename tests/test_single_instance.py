"""
The guard that stops two bots sharing one state file.

The contention test spawns a real second process and has it try the real lock,
because a mocked lock proves only that the mock was called. The Windows branch
cannot be exercised here - the suite runs on Linux - so it is checked by
selection and by its contract, and says plainly that it is unproven.
"""
import contextlib
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import single_instance as si

ROOT = Path(__file__).resolve().parent.parent


def test_the_lock_sits_beside_the_state_file(tmp_path):
    state = tmp_path / ".lathe_state.json"
    assert si.lock_path(state) == tmp_path / ".lathe_state.json.lock"


def test_a_relative_state_path_does_not_need_a_directory(tmp_path, monkeypatch):
    """config.yaml ships state.path as a bare '.lathe_state.json'."""
    monkeypatch.chdir(tmp_path)
    with si.SingleInstance(".lathe_state.json"):
        assert (tmp_path / ".lathe_state.json.lock").exists()


def test_one_bot_acquires(tmp_path):
    with si.SingleInstance(tmp_path / "s.json") as guard:
        assert guard._handle is not None


def test_the_same_process_releases_and_can_retake(tmp_path):
    state = tmp_path / "s.json"
    with si.SingleInstance(state):
        pass
    with si.SingleInstance(state):      # no leak from the first
        pass


def test_a_leftover_lock_file_does_not_block_a_later_run(tmp_path):
    """
    The file's existence means nothing; only the lock does. A run that was
    killed leaves the file behind, and the next night must still start.
    """
    state = tmp_path / "s.json"
    si.lock_path(state).write_text("", encoding="utf-8")
    with si.SingleInstance(state):
        pass


# --- real contention, in a real second process -------------------------------

HOLDER = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, %r)
    import single_instance as si
    guard = si.SingleInstance(sys.argv[1]).acquire()
    print("HELD", flush=True)
    time.sleep(30)
""")


@contextlib.contextmanager
def holding(state):
    """
    Run a second process that holds the lock, and always reap it.

    Every subprocess in this file goes through here. Built inline, a Popen
    outlives a failing assertion, and pytest.ini turns the ResourceWarning
    from its __del__ into an error that buries the real failure - which is
    exactly what happened the first time these tests were mutation-checked.
    """
    proc = subprocess.Popen(
        [sys.executable, "-c", HOLDER % str(ROOT), str(state)],
        stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "HELD", "holder never started"
        yield proc
    finally:
        proc.kill()
        proc.wait(timeout=10)
        proc.stdout.close()


@pytest.fixture
def holder(tmp_path):
    """A state file whose lock is held by another process."""
    state = tmp_path / "s.json"
    with holding(state):
        yield state


@pytest.mark.skipif(os.name == "nt", reason="POSIX lock path")
def test_a_second_bot_is_refused_while_the_first_holds_it(holder):
    with pytest.raises(si.AlreadyRunning):
        si.SingleInstance(holder).acquire()


@pytest.mark.skipif(os.name == "nt", reason="POSIX lock path")
def test_the_refusal_explains_the_risk_and_the_way_out(holder):
    with pytest.raises(si.AlreadyRunning) as caught:
        si.SingleInstance(holder).acquire()
    message = str(caught.value)
    assert "already running" in message
    assert "state.path" in message          # how to run a second one deliberately
    assert "limits would not hold" in message   # why it matters


@pytest.mark.skipif(os.name == "nt", reason="POSIX lock path")
def test_the_lock_is_released_when_the_holder_dies(tmp_path):
    """
    The reason for an OS lock rather than a pid file: a killed bot must not
    lock the next night out.
    """
    state = tmp_path / "s.json"
    with holding(state), pytest.raises(si.AlreadyRunning):
        si.SingleInstance(state).acquire()
    # holding() has killed it by here
    with si.SingleInstance(state):          # the next run gets in
        pass


# --- the Windows branch, which cannot run here -------------------------------

def test_the_platform_picks_the_right_locker(monkeypatch):
    monkeypatch.setattr(si.os, "name", "nt")
    assert si.locker() is si._lock_windows
    monkeypatch.setattr(si.os, "name", "posix")
    assert si.locker() is si._lock_posix


def test_a_refused_windows_lock_is_reported_as_already_running(tmp_path, monkeypatch):
    """
    msvcrt.locking raises OSError when the range is held. That is the contract
    the refusal depends on, so the translation is checked even though the real
    call cannot be made on this platform.
    """
    def refuse(_handle):
        raise OSError(36, "Resource deadlock avoided")

    monkeypatch.setattr(si, "locker", lambda: refuse)
    with pytest.raises(si.AlreadyRunning):
        si.SingleInstance(tmp_path / "s.json").acquire()


def test_a_refused_lock_leaves_no_open_handle(tmp_path, monkeypatch):
    """A refused acquire must not leak the file object it opened."""
    def refuse(_handle):
        raise OSError(36, "held")

    monkeypatch.setattr(si, "locker", lambda: refuse)
    guard = si.SingleInstance(tmp_path / "s.json")
    with pytest.raises(si.AlreadyRunning):
        guard.acquire()
    assert guard._handle is None


def test_the_lock_is_taken_at_the_start_of_the_file(tmp_path, monkeypatch):
    """
    msvcrt.locking locks a byte range from wherever the handle is sitting, and
    "a+" opens at the end of the file. Without the seek, two Windows processes
    would lock different ranges and each conclude it was alone - the exact
    failure this module exists to prevent. flock ignores the position entirely,
    so on Linux the mistake is invisible: hence checking the position directly
    rather than trusting the contention tests to notice.
    """
    seen = {}

    def record_position(handle):
        seen["position"] = handle.tell()

    state = tmp_path / "s.json"
    # The file must already hold bytes for this to prove anything: on an empty
    # file the end IS position 0, so a missing seek looks identical. A lock file
    # left over from any run that ever wrote to it is the real case.
    si.lock_path(state).write_text("12345", encoding="utf-8")

    monkeypatch.setattr(si, "locker", lambda: record_position)
    with si.SingleInstance(state):                  # released, or the handle leaks
        pass
    assert seen["position"] == 0, (
        f"the lock was taken at byte {seen['position']}, not 0: on Windows two "
        f"processes would lock different ranges and both start")
