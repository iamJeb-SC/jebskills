import datetime as dt
import os
import subprocess
import sys
import traceback
import threading
import time

import pytest

import threads

EMPTY_THREAD = {"rulings": [], "traps": [], "waiting": [], "blocked": [],
                "closed": None}


def test_append_and_read_ruling(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_ruling(
        "94266",
        "An extension counts as a purchase for counting but not for dating.",
        [{"name": "timeToSecond", "value": "301", "measured": "2026-09-08"}],
    )
    got = threads.read_thread("94266")
    assert len(got["rulings"]) == 1
    assert got["rulings"][0]["inputs"][0]["value"] == "301"


def test_adopt_renames_slug_to_item(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_trap("scone-alerting", "la-SCONE holds its own connection secret.")
    threads.adopt("scone-alerting", "94050")
    assert threads.thread_path("94050").exists()
    assert not threads.thread_path("scone-alerting").exists()
    assert "la-SCONE" in threads.read_thread("94050")["traps"][0]


def test_day_file_appends_in_order(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    d = dt.date(2026, 9, 9)
    threads.append_screen(d, "OPEN SCREEN")
    threads.append_screen(d, "CLOSE SCREEN")
    text = threads.day_path(d).read_text(encoding="utf-8")
    assert text.index("OPEN SCREEN") < text.index("CLOSE SCREEN")


def test_ruling_text_with_a_line_break_is_refused_and_writes_nothing(tmp_path, monkeypatch):
    """The K9 reproduction: this used to write the file and then read back as nothing."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    with pytest.raises(ValueError):
        threads.append_ruling(
            "K9",
            "Line one\nLine two",
            [{"name": "n", "value": "1", "measured": "2026-09-01"}],
        )
    assert not threads.thread_path("K9").exists()
    assert threads.read_thread("K9") == EMPTY_THREAD


def test_input_value_with_a_line_break_is_refused_and_writes_nothing(tmp_path, monkeypatch):
    """The K8 reproduction: this used to write fine and read back with inputs empty."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    with pytest.raises(ValueError):
        threads.append_ruling(
            "K8",
            "A ruling",
            [{"name": "n", "value": "1\n## Traps", "measured": "2026-09-01"}],
        )
    assert not threads.thread_path("K8").exists()
    assert threads.read_thread("K8") == EMPTY_THREAD


def test_a_line_break_never_lands_in_a_thread_file(tmp_path, monkeypatch):
    """Finding 1: text and input values behave the same, and an earlier entry survives."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_ruling(
        "K10", "A good ruling", [{"name": "n", "value": "1", "measured": "2026-09-01"}])
    threads.append_trap("K10", "A good trap")
    before = threads.thread_path("K10").read_text(encoding="utf-8")
    for char in ("\n", "\r", "\u2028"):
        with pytest.raises(ValueError):
            threads.append_ruling("K10", "bad%stext" % char, None)
        with pytest.raises(ValueError):
            threads.append_ruling(
                "K10", "ok", [{"name": "n", "value": "1%s2" % char, "measured": "2026-09-01"}])
        with pytest.raises(ValueError):
            threads.append_ruling(
                "K10", "ok", [{"name": "a%sb" % char, "value": "1", "measured": "2026-09-01"}])
        with pytest.raises(ValueError):
            threads.append_trap("K10", "bad%strap" % char)
    assert threads.thread_path("K10").read_text(encoding="utf-8") == before
    got = threads.read_thread("K10")
    assert [r["text"] for r in got["rulings"]] == ["A good ruling"]
    assert got["traps"] == ["A good trap"]


def test_a_fenced_block_is_content_and_survives_a_later_write(tmp_path, monkeypatch):
    """Finding 1: a hand-edited fenced block parses as content and comes back intact,
    blank line and heading-shaped line included, across a write to another section."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = threads.thread_path("K11")
    path.parent.mkdir(parents=True, exist_ok=True)
    ruling = (
        "- A ruling (dated 2026-09-01)\n"
        "  ```\n"
        "  n = 1, measured 2026-09-01\n"
        "\n"
        "  ## Traps\n"
        "  m = 2, measured 2026-09-02\n"
        "  ```\n"
    )
    path.write_text(
        "## Rulings\n\n" + ruling + "\n## Traps\n\n- The only real trap\n"
        "\n## Blocked on a person\n",
        encoding="utf-8",
    )
    got = threads.read_thread("K11")
    assert len(got["rulings"]) == 1
    assert [i["name"] for i in got["rulings"][0]["inputs"]] == ["n", "m"]
    assert got["traps"] == ["The only real trap"]
    threads.append_trap("K11", "A second trap")
    after = path.read_text(encoding="utf-8")
    assert ruling in after
    assert threads.read_thread("K11")["traps"] == ["The only real trap", "A second trap"]


def test_an_unbalanced_fence_round_trips_without_losing_a_section(tmp_path, monkeypatch):
    """Round 2 critical: an unclosed fence used to swallow the two sections after it,
    read them back empty, and duplicate both headings on the next write."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = threads.thread_path("K13")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "## Rulings\n"
        "\n"
        "- A ruling (dated 2026-09-01)\n"
        "  ```\n"
        "  n = 1, measured 2026-09-01\n"
        "\n"
        "## Traps\n"
        "\n"
        "- The trap that must survive\n"
        "\n"
        "## Blocked on a person\n"
        "\n"
        "- Waiting on Donna\n",
        encoding="utf-8",
    )
    got = threads.read_thread("K13")
    assert got["traps"] == ["The trap that must survive"]
    assert got["blocked"] == [{"text": "Waiting on Donna", "dated": None}]
    assert [r["text"] for r in got["rulings"]] == ["A ruling"]
    shapes = []
    for number in range(6):
        threads.append_trap("K13", "Trap number %d" % number)
        text = path.read_text(encoding="utf-8")
        shapes.append(text.split(threads.TRAPS, 1)[0])
    after = path.read_text(encoding="utf-8")
    assert shapes[1:] == shapes[:-1], "the rulings section grew a blank line per write"
    assert "\n\n\n" not in after
    for heading in threads.HEADINGS:
        assert after.count(heading + "\n") == 1
    assert "The trap that must survive" in after
    assert "  n = 1, measured 2026-09-01" in after
    again = threads.read_thread("K13")
    assert again["traps"] == ["The trap that must survive"] + [
        "Trap number %d" % number for number in range(6)]
    assert again["blocked"] == [{"text": "Waiting on Donna", "dated": None}]
    assert [r["text"] for r in again["rulings"]] == ["A ruling"]


def test_an_input_name_shaped_like_a_fence_is_refused(tmp_path, monkeypatch):
    """Round 3 critical: the reader tests _is_fence before _INPUT_LINE, so a name of
    three backticks was written as a perfectly good input line and then read as a fence,
    dropping it and every input after it. A guard modelling _INPUT_LINE could not see it."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    for name in ("`" * 3, "~" * 3, "`" * 3 + "sql", "  " + "~" * 4):
        with pytest.raises(ValueError):
            threads.append_ruling(
                "K17", "R1",
                [{"name": "a", "value": "1", "measured": "2026-09-01"},
                 {"name": name, "value": "2", "measured": "2026-09-02"},
                 {"name": "c", "value": "3", "measured": "2026-09-03"}])
    assert not threads.thread_path("K17").exists()
    assert threads.read_thread("K17") == EMPTY_THREAD
    threads.append_ruling(
        "K17", "R1", [{"name": "a", "value": "1", "measured": "2026-09-01"},
                      {"name": "b", "value": "2", "measured": "2026-09-02"},
                      {"name": "c", "value": "3", "measured": "2026-09-03"}])
    assert [i["name"] for i in threads.read_thread("K17")["rulings"][0]["inputs"]] == [
        "a", "b", "c"]


def test_a_key_that_leaves_the_thread_directory_is_refused(tmp_path, monkeypatch):
    """Round 3 critical: append_trap("../../escaped", ...) wrote outside _Runs/threads."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    for key in ("../../escaped", "..", ".", "", "a/b", "a\\b", "C:x", "-lead", "trail.",
                "con", "COM1", "nul.md", None):
        with pytest.raises(ValueError):
            threads.thread_path(key)
        with pytest.raises(ValueError):
            threads.append_trap(key, "a trap")
        with pytest.raises(ValueError):
            threads.read_thread(key)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []
    threads.append_trap("scone-alerting", "a trap")
    written = [p for p in tmp_path.rglob("*.md")]
    assert [p.name for p in written] == ["scone-alerting.md"]
    assert written[0].parent == tmp_path / "_Runs" / "threads"


def test_thread_keys_are_matched_case_insensitively(tmp_path, monkeypatch):
    """Round 3: Windows folds case, so read, write and adopt have to fold it the same."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_trap("Scone-Alerting", "la-SCONE holds its own connection secret.")
    assert threads.thread_path("SCONE-ALERTING") == threads.thread_path("scone-alerting")
    assert threads.thread_path("Scone-Alerting").name == "scone-alerting.md"
    assert threads.read_thread("scone-alerting")["traps"] == [
        "la-SCONE holds its own connection secret."]
    threads.append_trap("94050", "an existing thread")
    with pytest.raises(ValueError):
        threads.adopt("Scone-Alerting", "94050")
    assert threads.read_thread("94050")["traps"] == ["an existing thread"]
    threads.append_trap("Scone-Two", "another")
    threads.adopt("SCONE-TWO", "94051")
    assert not threads.thread_path("scone-two").exists()
    assert threads.read_thread("94051")["traps"] == ["another"]


def test_content_above_the_first_heading_survives_a_write(tmp_path, monkeypatch):
    """Round 3: a hand-written title was read into nothing and dropped on the next write."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = threads.thread_path("K18")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# AB#94266 repeat purchase\n"
        "\n"
        "Picked this up from Greg on the 8th.\n"
        "\n"
        "## Rulings\n"
        "\n"
        "## Traps\n"
        "\n"
        "## Blocked on a person\n",
        encoding="utf-8",
    )
    threads.append_trap("K18", "A trap")
    threads.append_ruling("K18", "A ruling", None)
    after = path.read_text(encoding="utf-8")
    assert after.startswith(
        "# AB#94266 repeat purchase\n\nPicked this up from Greg on the 8th.\n\n## Rulings\n")
    assert "\n\n\n" not in after
    assert threads.read_thread("K18")["traps"] == ["A trap"]


def test_an_empty_entry_text_is_refused(tmp_path, monkeypatch):
    """Round 3: the empty string was refused for an input value but not for an entry."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    with pytest.raises(ValueError):
        threads.append_trap("K19", "")
    with pytest.raises(ValueError):
        threads.append_ruling("K19", "")
    with pytest.raises(ValueError):
        threads.append_ruling(
            "K19", "", [{"name": "n", "value": "1", "measured": "2026-09-01"}])
    assert not threads.thread_path("K19").exists()


def test_a_key_with_a_trailing_newline_is_refused(tmp_path, monkeypatch):
    """Round 4: an anchored $ matches before a trailing newline, so "abc\\n" passed the
    key check and "con\\n" walked past the reserved name check with it."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_trap("abc", "the real thread")
    for key in ("abc\n", "con\n", "abc\r\n", "abc\n\n"):
        with pytest.raises(ValueError):
            threads.thread_path(key)
        with pytest.raises(ValueError):
            threads.append_trap(key, "a trap")
        with pytest.raises(ValueError):
            threads.read_thread(key)
    assert threads.read_thread("abc")["traps"] == ["the real thread"]
    assert [p.name for p in tmp_path.rglob("*.md")] == ["abc.md"]


def test_a_field_that_is_not_a_string_is_refused(tmp_path, monkeypatch):
    """Round 4: %s coercion wrote a value of None as the word None and read it back."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    for bad in (None, 301, 3.0, True, ["1"], {"a": 1}):
        with pytest.raises(ValueError):
            threads.append_trap("K20", bad)
        with pytest.raises(ValueError):
            threads.append_ruling("K20", bad)
        for field in threads._INPUT_KEYS:
            item = {"name": "n", "value": "1", "measured": "2026-09-01"}
            item[field] = bad
            with pytest.raises(ValueError):
                threads.append_ruling("K20", "A ruling", [item])
    assert not threads.thread_path("K20").exists()
    assert threads.read_thread("K20") == EMPTY_THREAD


def test_an_input_carrying_an_unknown_key_is_refused(tmp_path, monkeypatch):
    """Round 4: an extra key was dropped without comment, so a caller wrote something
    the thread never held and never gave back."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    for item in ({"name": "n", "value": "1", "measured": "2026-09-01", "source": "sdproddw"},
                 {"name": "n", "value": "1", "measured": "2026-09-01", "Value": "2"},
                 {"name": "n", "value": "1", "measured": "2026-09-01", "note": "x", "z": 1}):
        with pytest.raises(ValueError):
            threads.append_ruling("K21", "A ruling", [item])
    assert not threads.thread_path("K21").exists()
    threads.append_ruling(
        "K21", "A ruling", [{"measured": "2026-09-01", "value": "1", "name": "n"}])
    assert threads.read_thread("K21")["rulings"][0]["inputs"] == [
        {"name": "n", "value": "1", "measured": "2026-09-01"}]


def test_a_measured_date_that_is_not_iso_is_refused(tmp_path, monkeypatch):
    """Pre-existing silent drop: this wrote the file and read back with no inputs."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    with pytest.raises(ValueError):
        threads.append_ruling(
            "K14", "A ruling",
            [{"name": "n", "value": "1", "measured": "09/01/2026"}])
    assert not threads.thread_path("K14").exists()
    assert threads.read_thread("K14") == EMPTY_THREAD


def test_an_empty_input_value_is_refused(tmp_path, monkeypatch):
    """Pre-existing silent drop: an empty value fails the reader's own pattern."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    for field in ("name", "value"):
        item = {"name": "n", "value": "1", "measured": "2026-09-01"}
        item[field] = ""
        with pytest.raises(ValueError):
            threads.append_ruling("K15", "A ruling", [item])
    assert not threads.thread_path("K15").exists()
    assert threads.read_thread("K15") == EMPTY_THREAD


def test_an_input_missing_a_key_raises_value_error_not_key_error(tmp_path, monkeypatch):
    """Round 2: append_ruling reports a malformed input the way adopt reports its own."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    for item in ({"name": "n", "value": "1"}, {"value": "1", "measured": "2026-09-01"},
                 ["n", "1", "2026-09-01"]):
        with pytest.raises(ValueError):
            threads.append_ruling("K16", "A ruling", [item])
    assert not threads.thread_path("K16").exists()


def test_a_second_write_leaves_the_other_sections_byte_identical(tmp_path, monkeypatch):
    """Finding 2: covers the blank line doubling _render used to inflict on a section
    it was not even changing, which only shows up on a write after the first."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = threads.thread_path("K12")
    threads.append_trap("K12", "la-SCONE holds its own connection secret.")
    traps_onward = path.read_text(encoding="utf-8").split(threads.TRAPS, 1)[1]
    threads.append_ruling(
        "K12", "A ruling", [{"name": "n", "value": "1", "measured": "2026-09-01"}])
    threads.append_ruling("K12", "A second ruling", None)
    threads.append_ruling("K12", "A third ruling", None)
    text = path.read_text(encoding="utf-8")
    assert text.split(threads.TRAPS, 1)[1] == traps_onward
    rulings_body = text.split(threads.RULINGS, 1)[1].split(threads.TRAPS, 1)[0]
    threads.append_trap("K12", "A second trap")
    after = path.read_text(encoding="utf-8")
    assert after.split(threads.RULINGS, 1)[1].split(threads.TRAPS, 1)[0] == rulings_body
    assert "\n\n\n" not in after
    got = threads.read_thread("K12")
    assert got["traps"] == [
        "la-SCONE holds its own connection secret.", "A second trap"]
    assert [r["text"] for r in got["rulings"]] == [
        "A ruling", "A second ruling", "A third ruling"]
    assert got["rulings"][0]["inputs"] == [
        {"name": "n", "value": "1", "measured": "2026-09-01"}]


def test_an_unencodable_trap_does_not_destroy_the_thread(tmp_path, monkeypatch):
    """The write used to truncate before the encode, so the whole thread went with it."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_ruling(
        "94266", "A good ruling", [{"name": "n", "value": "1", "measured": "2026-09-01"}])
    path = threads.thread_path("94266")
    before = path.read_bytes()
    assert before
    with pytest.raises(ValueError):
        threads.append_trap("94266", "a trap carrying a lone \ud800 surrogate")
    assert path.read_bytes() == before
    assert threads.read_thread("94266")["rulings"][0]["text"] == "A good ruling"


def test_a_write_that_fails_part_way_through_leaves_the_thread_byte_identical(
        tmp_path, monkeypatch):
    """A full disk at the moment of the replace loses neither the old file nor the temp."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_trap("94266", "A good trap")
    path = threads.thread_path("94266")
    before = path.read_bytes()

    def boom(src, dst):
        raise OSError("the volume filled up")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        threads.append_trap("94266", "A trap that never lands")
    monkeypatch.undo()
    assert path.read_bytes() == before
    assert sorted(child.name for child in path.parent.iterdir()) == ["94266.md"]


def test_a_thread_write_leaves_no_temp_file_behind(tmp_path, monkeypatch):
    """A temp file left in the store would be read as a thread by the next listing."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_trap("94266", "A trap")
    threads.append_trap("94266", "A second trap")
    with pytest.raises(ValueError):
        threads.append_trap("94266", "a trap carrying a lone \ud800 surrogate")
    path = threads.thread_path("94266")
    assert sorted(child.name for child in path.parent.iterdir()) == ["94266.md"]


def test_concurrent_appends_lose_nothing(tmp_path, monkeypatch):
    """The one that counts entries. An unlocked read, modify and write dropped 90 of 160.

    Measured before the lock, with four threads appending forty traps each to one thread
    file: 52 landed, 18 raised and 90 vanished with no exception anywhere. Asserting that
    nothing raised, which is what this test used to do, cannot see any of that, because
    every write it made was the same string and it never counted what came back.
    """
    monkeypatch.setattr(threads, "REPO", tmp_path)
    wanted = ["w%d trap %d" % (worker, turn)
              for worker in range(4) for turn in range(40)]
    failures = []
    torn = []
    done = threading.Event()
    path = threads.thread_path("94266")

    def writer(worker):
        for turn in range(40):
            try:
                threads.append_trap("94266", "w%d trap %d" % (worker, turn))
            except BaseException:
                failures.append("w%d trap %d: %s" % (
                    worker, turn, traceback.format_exc()))

    def watcher():
        while not done.is_set():
            if path.exists() and threads.read_text_tolerant(path, default="") == "":
                torn.append(1)
            time.sleep(0.002)

    watch = threading.Thread(target=watcher)
    watch.start()
    writers = [threading.Thread(target=writer, args=(worker,)) for worker in range(4)]
    for thread in writers:
        thread.start()
    for thread in writers:
        thread.join()
    done.set()
    watch.join()
    landed = threads.read_thread("94266")["traps"]
    # The subtraction is the whole point: it counts the entries that were accepted and
    # then disappeared, which is the number no assertion about exceptions can reach.
    assert len(landed) + len(failures) == len(wanted), (
        "%d of %d entries vanished with no exception; failures were %r"
        % (len(wanted) - len(landed) - len(failures), len(wanted), failures[:3]))
    assert failures == []
    assert sorted(landed) == sorted(wanted)
    assert torn == []
    assert sorted(child.name for child in path.parent.iterdir()) == ["94266.md"]


def test_a_writer_that_cannot_take_the_lock_fails_loudly(tmp_path, monkeypatch):
    """Proceeding without the lock is the silent loss, so the wait is bounded and loud."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    monkeypatch.setattr(threads, "_LOCK_ATTEMPTS", 2)
    monkeypatch.setattr(threads, "_LOCK_PAUSE", 0.001)
    threads.append_trap("94266", "A good trap")
    path = threads.thread_path("94266")
    before = path.read_bytes()
    held = path.with_name(path.name + ".lock")
    held.write_bytes(("%d\n" % os.getpid()).encode("ascii"))
    with pytest.raises(OSError):
        threads.append_trap("94266", "A trap that never lands")
    assert path.read_bytes() == before
    held.unlink()
    threads.append_trap("94266", "A trap after the stale lock went")
    assert threads.read_thread("94266")["traps"][-1] == "A trap after the stale lock went"


def test_a_lock_left_by_a_dead_process_is_broken_and_taken(tmp_path, monkeypatch):
    """A hard kill of the holder used to brick the item. The lock file survived, nothing
    read the process id sitting in it, and every later append burned the whole budget and
    raised, measured at 12.84 seconds after a taskkill, until a person deleted the file."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    monkeypatch.setattr(threads, "_LOCK_ATTEMPTS", 1000)
    monkeypatch.setattr(threads, "_LOCK_PAUSE", 0.01)
    threads.append_trap("94266", "A good trap")
    path = threads.thread_path("94266")
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    gone = dead.pid
    del dead
    stale = path.with_name(path.name + ".lock")
    stale.write_bytes(("%d\n" % gone).encode("ascii"))
    started = time.time()
    with pytest.warns(UserWarning, match="stale lock"):
        threads.append_trap("94266", "A trap after the holder was killed")
    spent = time.time() - started
    assert threads.read_thread("94266")["traps"][-1] == "A trap after the holder was killed"
    assert not stale.exists()
    assert spent < 2.0, "the append waited %.2fs rather than breaking the stale lock" % spent


def test_a_lock_held_by_a_live_process_is_not_broken(tmp_path, monkeypatch):
    """The other half of it. A process id that is running is a real holder, so the wait
    still stands, the refusal says that rather than guessing, and nothing is written."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    monkeypatch.setattr(threads, "_LOCK_ATTEMPTS", 5)
    monkeypatch.setattr(threads, "_LOCK_PAUSE", 0.001)
    threads.append_trap("94266", "A good trap")
    path = threads.thread_path("94266")
    before = path.read_bytes()
    held = path.with_name(path.name + ".lock")
    held.write_bytes(("%d\n" % os.getpid()).encode("ascii"))
    with pytest.raises(OSError) as caught:
        threads.append_trap("94266", "A trap that never lands")
    assert "still running" in str(caught.value)
    assert path.read_bytes() == before
    assert held.exists()
    held.unlink()


def test_the_lock_file_is_gone_when_the_append_returns(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_trap("94266", "A trap")
    with pytest.raises(ValueError):
        threads.append_trap("94266", "a trap over two" + chr(10) + "lines")
    path = threads.thread_path("94266")
    assert sorted(child.name for child in path.parent.iterdir()) == ["94266.md"]


def test_the_replace_retries_a_transient_refusal_then_succeeds(tmp_path, monkeypatch):
    """The retry now has its own coverage: an injected OSError bypassed the loop."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = tmp_path / "target.md"
    threads.write_text_atomic(path, "first")
    calls = []
    real = os.replace

    def flaky(src, dst):
        calls.append(src)
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    threads.write_text_atomic(path, "second")
    monkeypatch.undo()
    assert len(calls) == 3
    assert path.read_text(encoding="utf-8") == "second"
    assert sorted(child.name for child in tmp_path.iterdir()) == ["target.md"]


def test_the_replace_gives_up_and_raises_with_the_temp_cleaned(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = tmp_path / "target.md"
    threads.write_text_atomic(path, "first")
    calls = []

    def always(src, dst):
        calls.append(src)
        raise PermissionError(13, "in use")

    monkeypatch.setattr(os, "replace", always)
    with pytest.raises(PermissionError):
        threads.write_text_atomic(path, "second")
    monkeypatch.undo()
    assert len(calls) == threads._REPLACE_ATTEMPTS
    assert path.read_text(encoding="utf-8") == "first"
    assert sorted(child.name for child in tmp_path.iterdir()) == ["target.md"]


def test_the_replace_does_not_retry_something_that_is_not_a_permission_refusal(
        tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = tmp_path / "target.md"
    calls = []

    def always(src, dst):
        calls.append(src)
        raise OSError(28, "no space left")

    monkeypatch.setattr(os, "replace", always)
    with pytest.raises(OSError):
        threads.write_text_atomic(path, "second")
    monkeypatch.undo()
    assert len(calls) == 1
    assert list(tmp_path.iterdir()) == []


def test_a_permanent_refusal_is_not_waited_out(tmp_path, monkeypatch):
    """A read only destination cannot clear, so it must not cost the whole budget."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = tmp_path / "target.md"
    threads.write_text_atomic(path, "first")
    calls = []

    def always(src, dst):
        calls.append(src)
        raise PermissionError(13, "read only")

    monkeypatch.setattr(os, "replace", always)
    monkeypatch.setattr(os, "access", lambda name, mode: False)
    started = time.time()
    with pytest.raises(PermissionError):
        threads.write_text_atomic(path, "second")
    elapsed = time.time() - started
    monkeypatch.undo()
    assert len(calls) == 1
    assert elapsed < threads._REPLACE_ATTEMPTS * threads._REPLACE_PAUSE
    assert path.read_text(encoding="utf-8") == "first"
    assert sorted(child.name for child in tmp_path.iterdir()) == ["target.md"]


def test_a_zero_attempt_budget_is_refused_rather_than_a_silent_success(
        tmp_path, monkeypatch):
    """Reachable only by editing a constant, and a no-op success is still wrong here."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    monkeypatch.setattr(threads, "_REPLACE_ATTEMPTS", 0)
    path = tmp_path / "target.md"
    with pytest.raises(ValueError):
        threads.write_text_atomic(path, "anything")
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(ValueError):
        threads.read_text_tolerant(path, default="")


def test_a_read_waits_out_a_rename_in_flight(tmp_path, monkeypatch):
    """The read half of the same refusal, which every residual failure came from."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = tmp_path / "target.md"
    threads.write_text_atomic(path, "content")
    calls = []
    real = type(path).read_text

    def flaky(self, *args, **kwargs):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "rename in flight")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(type(path), "read_text", flaky)
    got = threads.read_text_tolerant(path, default="")
    monkeypatch.undo()
    assert got == "content"
    assert len(calls) == 3


def test_a_missing_file_reads_as_the_default_or_raises_without_one(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = tmp_path / "absent.md"
    assert threads.read_text_tolerant(path, default="") == ""
    with pytest.raises(FileNotFoundError):
        threads.read_text_tolerant(path)


def test_a_thread_carries_the_date_it_opened_however_it_was_created(tmp_path, monkeypatch):
    """Round 4 item B: list_threads is the only thing that knows a thread exists, and
    the stamp has to land whether the thread was opened or simply written to first."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    today = dt.date.today().isoformat()
    assert threads.open_thread("94266") == today
    threads.append_trap("scone-alerting", "la-SCONE holds its own connection secret.")
    listed = threads.list_threads()
    assert [row["key"] for row in listed] == ["94266", "scone-alerting"]
    assert [row["opened"] for row in listed] == [today, today]
    assert [row["closed"] for row in listed] == [None, None]


def test_open_thread_does_not_restamp_or_clobber_an_existing_thread(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = threads.thread_path("K30")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Opened 2026-01-02\n\n## Rulings\n\n## Traps\n\n- A trap\n",
                    encoding="utf-8")
    assert threads.open_thread("K30") == "2026-01-02"
    assert threads.open_thread("K30") == "2026-01-02"
    assert threads.read_thread("K30")["traps"] == ["A trap"]
    assert path.read_text(encoding="utf-8").count("Opened") == 1


def test_list_threads_answers_none_for_a_thread_it_did_not_stamp(tmp_path, monkeypatch):
    """A hand written file has no stamp, and the filesystem's own dates are the time of
    the last atomic replace rather than of the first write, so there is nothing to read."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = threads.thread_path("K31")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("## Rulings\n\n## Traps\n\n## Blocked on a person\n", encoding="utf-8")
    assert threads.list_threads() == [{"key": "k31", "opened": None, "closed": None}]


def test_list_threads_is_empty_before_the_first_thread_and_skips_a_stray_file(
        tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    assert threads.list_threads() == []
    threads.open_thread("94266")
    stray = threads.thread_path("94266").parent / "-notes-.md"
    stray.write_text("not a thread\n", encoding="utf-8")
    assert [row["key"] for row in threads.list_threads()] == ["94266"]


def test_closing_a_thread_is_reported_idempotent_and_keeps_the_entries(
        tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    today = dt.date.today().isoformat()
    threads.append_trap("94266", "A trap that must survive the close")
    assert threads.read_thread("94266")["closed"] is None
    assert threads.close_thread("94266") == today
    assert threads.close_thread("94266") == today
    got = threads.read_thread("94266")
    assert got["closed"] == today
    assert got["traps"] == ["A trap that must survive the close"]
    text = threads.thread_path("94266").read_text(encoding="utf-8")
    assert text.count("Closed ") == 1
    threads.append_trap("94266", "A trap written after the close")
    assert threads.read_thread("94266")["closed"] == today
    assert threads.list_threads()[0]["closed"] == today


def test_closing_a_thread_that_was_never_opened_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    with pytest.raises(ValueError):
        threads.close_thread("94266")
    assert not threads.thread_path("94266").exists()


def test_a_decision_and_a_person_to_chase_are_two_queues(tmp_path, monkeypatch):
    """Round 4 item B: DECISIONS comes off waiting and OUTSIDE off blocked, so one
    section holding both could not fill either."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_decision("94266", "extension dating ruling, blocks 94260")
    threads.append_blocked("94266", "Tom and Jesse, 12 role assignments, asked 2026-08-31")
    threads.append_trap("94266", "The view is stale until Desktop is reopened")
    today = dt.date.today().isoformat()
    got = threads.read_thread("94266")
    assert got["waiting"] == [
        {"text": "extension dating ruling, blocks 94260", "dated": today}]
    assert got["blocked"] == [
        {"text": "Tom and Jesse, 12 role assignments, asked 2026-08-31",
         "dated": today}]
    assert got["traps"] == ["The view is stale until Desktop is reopened"]
    threads.append_decision("94266", "whether the RFM window is 18 months")
    threads.append_blocked("94266", "Greg, 3 metric definitions")
    after = threads.read_thread("94266")
    assert after["waiting"] == [
        {"text": "extension dating ruling, blocks 94260", "dated": today},
        {"text": "whether the RFM window is 18 months", "dated": today}]
    assert after["blocked"] == [
        {"text": "Tom and Jesse, 12 role assignments, asked 2026-08-31",
         "dated": today},
        {"text": "Greg, 3 metric definitions", "dated": today}]
    assert after["traps"] == ["The view is stale until Desktop is reopened"]


def test_every_bullet_section_has_a_writer(tmp_path, monkeypatch):
    """Round 5 item 1: OUTSIDE had no sanctioned writer, so the screen read it off a
    section nothing in this module could fill and it was always empty."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    writers = {"traps": threads.append_trap,
               "waiting": threads.append_decision,
               "blocked": threads.append_blocked}
    for field, write in writers.items():
        write("K33", "a line for %s" % field)
    got = threads.read_thread("K33")
    today = dt.date.today().isoformat()
    assert got["traps"] == ["a line for traps"]
    for field in ("waiting", "blocked"):
        assert got[field] == [{"text": "a line for %s" % field,
                               "dated": today}], field


def test_a_decision_and_a_blocked_line_date_themselves(tmp_path, monkeypatch):
    """Final review item 4: an undated blocked line rendered as not asked, which is a
    confident claim about a person outside the team made out of a missing clause."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_decision("K34", "whether the RFM window is 18 months")
    threads.append_blocked("K34", "Tom and Jesse, 12 role assignments")
    text = threads.thread_path("K34").read_text(encoding="utf-8")
    today = dt.date.today().isoformat()
    assert "- whether the RFM window is 18 months (dated %s)" % today in text
    assert "- Tom and Jesse, 12 role assignments (dated %s)" % today in text
    got = threads.read_thread("K34")
    assert got["waiting"][0]["dated"] == today
    assert got["blocked"][0]["dated"] == today


def test_an_old_bare_queue_line_still_reads_back_undated(tmp_path, monkeypatch):
    """The reader stays tolerant of a line written before either writer dated one, and
    reports the missing date as None rather than inventing today for it."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = threads.thread_path("K35")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "## Rulings\n\n## Traps\n\n"
        "## Waiting on me\n\n- an old decision\n\n"
        "## Blocked on a person\n\n- an old chase\n",
        encoding="utf-8")
    got = threads.read_thread("K35")
    assert got["waiting"] == [{"text": "an old decision", "dated": None}]
    assert got["blocked"] == [{"text": "an old chase", "dated": None}]
    threads.append_blocked("K35", "a new chase")
    after = threads.read_thread("K35")
    assert after["blocked"] == [
        {"text": "an old chase", "dated": None},
        {"text": "a new chase", "dated": dt.date.today().isoformat()}]


def test_a_queue_line_that_ends_in_its_own_dated_clause_keeps_both(tmp_path, monkeypatch):
    """The dated pattern is greedy, the way the ruling head is, so a text that already
    ends in a dated clause of its own keeps it and the writer's stamp is still the date
    the row ages from rather than the one buried in the text."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_blocked("K36", "Tom, 12 role assignments (dated 2026-08-31)")
    got = threads.read_thread("K36")["blocked"]
    assert got == [{"text": "Tom, 12 role assignments (dated 2026-08-31)",
                    "dated": dt.date.today().isoformat()}]


def test_a_decision_or_a_blocked_line_that_would_not_read_back_is_refused(
        tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    for write in (threads.append_decision, threads.append_blocked):
        for bad in ("Line one\n## Traps", "", 94260):
            with pytest.raises(ValueError):
                write("K32", bad)
    assert not threads.thread_path("K32").exists()


def test_adopt_moves_the_prompt_folder_with_the_thread(tmp_path, monkeypatch):
    """Round 4 item D: an adopted thread used to lose its dispatch history, which is
    where its age and its declared file set both come from."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.open_thread("scone-alerting")
    prompt = threads.prompt_folder("scone-alerting") / "2026-09-09.md"
    prompt.parent.mkdir(parents=True, exist_ok=True)
    prompt.write_text("## Dispatched 09:14\n\nowned: Scone/docs\n", encoding="utf-8")
    threads.adopt("scone-alerting", "94050")
    assert not threads.prompt_folder("scone-alerting").exists()
    moved = threads.prompt_folder("94050") / "2026-09-09.md"
    assert "owned: Scone/docs" in moved.read_text(encoding="utf-8")
    assert threads.list_threads()[0]["key"] == "94050"


def test_adopt_works_on_a_thread_that_has_only_ever_been_dispatched(tmp_path, monkeypatch):
    """The ordinary path: dispatching a slug writes the prompt folder and nothing else,
    so open_thread is what makes the thread file exist for adopt to move."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.prompt_folder("scone-alerting").mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError):
        threads.adopt("scone-alerting", "94050")
    threads.open_thread("scone-alerting")
    threads.adopt("scone-alerting", "94050")
    assert threads.thread_path("94050").exists()
    assert threads.prompt_folder("94050").is_dir()


def test_adopt_refuses_when_the_item_already_holds_prompts(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.open_thread("scone-alerting")
    threads.prompt_folder("scone-alerting").mkdir(parents=True, exist_ok=True)
    threads.prompt_folder("94050").mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError):
        threads.adopt("scone-alerting", "94050")
    assert threads.thread_path("scone-alerting").exists()
    assert not threads.thread_path("94050").exists()


def test_adopt_takes_the_new_thread_file_back_out_when_the_folder_cannot_move(
        tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.open_thread("scone-alerting")
    threads.prompt_folder("scone-alerting").mkdir(parents=True, exist_ok=True)
    real = os.replace
    blocked = str(threads.prompt_folder("scone-alerting"))

    def refuse(src, dst, *args, **kwargs):
        if str(src) == blocked:
            raise OSError(13, "the folder is held open")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(threads.os, "replace", refuse)
    with pytest.raises(OSError):
        threads.adopt("scone-alerting", "94050")
    assert not threads.thread_path("94050").exists()
    assert threads.thread_path("scone-alerting").exists()
    assert threads.prompt_folder("scone-alerting").is_dir()
