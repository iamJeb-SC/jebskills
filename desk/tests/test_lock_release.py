"""The release of a thread lock while somebody else has the lock file open.

A waiter reads the holder's process id out of the lock file after half a second of
contention. On Windows a file cannot be deleted while another handle is open on it, so a
release that landed during that read used to fail without a word and leave the lock
behind, held by a process that was still running and so could never be broken.
"""

import os
import threading

import pytest

import threads

windows_only = pytest.mark.skipif(
    os.name != "nt", reason="an open handle only blocks a delete on Windows")


@windows_only
def test_the_control_an_open_reader_does_block_a_plain_delete(tmp_path):
    """What the fix has to get past, shown first, so the test below cannot pass by luck."""
    held = tmp_path / "held.lock"
    held.write_text("1\n", encoding="ascii")
    with open(held, "r", encoding="ascii"):
        with pytest.raises(PermissionError):
            os.unlink(held)
    os.unlink(held)


@windows_only
def test_a_lock_is_released_though_a_waiter_was_reading_it_at_that_moment(tmp_path):
    target = tmp_path / "thread.md"
    lock = tmp_path / "thread.md.lock"
    with threads.locked(target):
        reader = open(lock, "r", encoding="ascii")
        closer = threading.Timer(0.15, reader.close)
        closer.start()
    closer.join()
    assert not lock.exists()
    # And the next writer gets it at once, which is what the lost release used to cost.
    with threads.locked(target):
        assert lock.exists()
    assert not lock.exists()


@windows_only
def test_a_lock_that_stays_open_is_left_rather_than_raised_on(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "_RELEASE_ATTEMPTS", 3)
    target = tmp_path / "thread.md"
    lock = tmp_path / "thread.md.lock"
    with threads.locked(target):
        reader = open(lock, "r", encoding="ascii")
    try:
        assert lock.exists()
    finally:
        reader.close()
    os.unlink(lock)


def test_a_lock_already_gone_is_a_clean_release(tmp_path):
    target = tmp_path / "thread.md"
    with threads.locked(target):
        os.unlink(tmp_path / "thread.md.lock") if os.name != "nt" else None
    assert not (tmp_path / "thread.md.lock").exists()
    threads._release_lock(str(tmp_path / "never-there.lock"))
