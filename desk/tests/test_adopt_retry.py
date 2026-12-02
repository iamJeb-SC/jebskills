"""threads.adopt when the binding is refused, and when nothing goes wrong at all.

adopt used to write the binding last. A binding that was refused, which is what a caller
taken for a run gets, then left the item's thread written, the prompt folder moved and
the slug's thread gone, and a second call stopped at "a thread already exists" with no
way forward. The binding is now written first, after every refusal, so a refused binding
leaves the slug whole and the same call can be made again.

The second half holds a call that succeeds first time to what it always produced. The
order adopt used before is kept below as a function, run in a second desk root on the
same inputs, and every file the two leave behind is compared byte for byte.
"""

import json
import os

import pytest

import run_record
import threads

SLUG = "mend-the-fence"
ITEM = "94050"
PROMPT = "## Dispatched 09:14\n\nBuild the fence along the lane.\n"


def _desk(root, store, project, monkeypatch):
    """One desk root with the garden concern open, and its own binding store."""
    monkeypatch.setattr(threads, "DESK_ROOT", root)
    monkeypatch.setattr(threads, "_ACTIVE", None)
    monkeypatch.setattr(run_record, "RECORD_DIR", store)
    return threads.open_concern("garden", project)


def _seed(with_prompts=True):
    """A slug thread with something in every part of it, and its dispatched prompt."""
    threads.open_thread(SLUG)
    threads.append_trap(SLUG, "the gate post is rotten")
    threads.append_ruling(SLUG, "Oak posts, not pine.",
                          [{"name": "posts", "value": "14", "measured": "2026-12-01"}])
    threads.append_decision(SLUG, "Which side the gate hangs on.")
    if with_prompts:
        folder = threads.prompt_folder(SLUG)
        folder.mkdir(parents=True)
        (folder / "2026-12-01.md").write_bytes(PROMPT.encode("utf-8"))


def _files(folder):
    """Every file under a folder, by its path from there, with the bytes it holds."""
    if not folder.exists():
        return {}
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*")) if path.is_file()}


def _adopt_as_it_was(slug, item):
    """adopt in the order the package had before, with the binding written last."""
    slug_path = threads.thread_path(slug)
    item_path = threads.thread_path(item)
    slug_folder = threads.prompt_folder(slug)
    item_folder = threads.prompt_folder(item)
    if item_path.exists():
        raise ValueError("a thread already exists for %r; adopt will not overwrite it"
                         % (item,))
    if item_folder.exists():
        raise ValueError(
            "%r already has a prompt folder at %s; adopt will not merge two threads' "
            "dispatched prompts" % (item, item_folder))
    if not slug_path.exists():
        raise ValueError("no thread file for slug %r to adopt" % (slug,))
    threads.write_text_atomic(item_path, threads.read_text_tolerant(slug_path))
    if slug_folder.is_dir():
        try:
            os.replace(str(slug_folder), str(item_folder))
        except OSError:
            threads._remove(str(item_path))
            raise
    slug_path.unlink()
    threads.bind_key(item)


def _refuse_once_at_bind_key(monkeypatch):
    """threads.bind_key rebound to raise the first time it is called and work after that."""
    real = threads.bind_key
    calls = []

    def once(key):
        calls.append(key)
        if len(calls) == 1:
            raise PermissionError("a run cannot bind a concern; the desk that dispatches "
                                  "it does")
        return real(key)

    monkeypatch.setattr(threads, "bind_key", once)
    return calls


def _refuse_once_as_a_run(monkeypatch):
    """The real refusal: the gate's own writer takes the caller for a run, once."""
    calls = []

    def owns():
        calls.append("asked")
        return len(calls) == 1

    monkeypatch.setattr(run_record, "caller_owns_a_run", owns)
    return calls


@pytest.mark.parametrize("refuse_once", [_refuse_once_at_bind_key, _refuse_once_as_a_run])
def test_a_refused_binding_moves_nothing_and_the_second_call_completes(
        tmp_path, monkeypatch, refuse_once):
    concern = _desk(tmp_path / "desk", tmp_path / "bindings", tmp_path, monkeypatch)
    _seed()
    before = _files(concern)
    assert sorted(before) == ["concern.json", "threads/%s.md" % SLUG,
                              "threads/%s/2026-12-01.md" % SLUG]
    calls = refuse_once(monkeypatch)

    with pytest.raises(PermissionError, match="a run cannot bind a concern"):
        threads.adopt(SLUG, ITEM)
    # The first call left the slug whole: nothing written, nothing moved, nothing bound.
    assert _files(concern) == before
    assert not threads.thread_path(ITEM).exists()
    assert not threads.prompt_folder(ITEM).exists()
    assert run_record.bound_concern(ITEM) is None
    assert _files(tmp_path / "bindings") == {}

    threads.adopt(SLUG, ITEM)
    assert len(calls) == 2

    # The thread, the prompt folder and the binding are all in place under the item.
    after = _files(concern)
    assert sorted(after) == ["concern.json", "threads/%s.md" % ITEM,
                             "threads/%s/2026-12-01.md" % ITEM]
    assert after["threads/%s.md" % ITEM] == before["threads/%s.md" % SLUG]
    assert after["threads/%s/2026-12-01.md" % ITEM] == PROMPT.encode("utf-8")
    assert after["concern.json"] == before["concern.json"]
    assert run_record.bound_concern(ITEM) == "garden"

    # And nothing is there twice: one thread, each entry once, one binding.
    assert not threads.thread_path(SLUG).exists()
    assert not threads.prompt_folder(SLUG).exists()
    assert sorted(p.name for p in (concern / "threads").iterdir()) == [ITEM, ITEM + ".md"]
    assert [row["key"] for row in threads.list_threads()] == [ITEM]
    thread = threads.read_thread(ITEM)
    assert thread["traps"] == ["the gate post is rotten"]
    assert [ruling["text"] for ruling in thread["rulings"]] == ["Oak posts, not pine."]
    assert [row["text"] for row in thread["waiting"]] == ["Which side the gate hangs on."]
    bindings = json.loads((tmp_path / "bindings" / run_record.BINDINGS_NAME).read_text(
        encoding="utf-8"))
    assert bindings == {ITEM: {"concern": "garden", "by": "desk-test-session"}}


def test_the_control_the_old_order_left_the_thread_half_moved(tmp_path, monkeypatch):
    """What the fix is for, shown on the order kept above: the second call cannot finish."""
    _desk(tmp_path / "desk", tmp_path / "bindings", tmp_path, monkeypatch)
    _seed()
    _refuse_once_at_bind_key(monkeypatch)
    with pytest.raises(PermissionError):
        _adopt_as_it_was(SLUG, ITEM)
    assert threads.thread_path(ITEM).exists() and not threads.thread_path(SLUG).exists()
    assert run_record.bound_concern(ITEM) is None
    with pytest.raises(ValueError, match="adopt will not overwrite it"):
        _adopt_as_it_was(SLUG, ITEM)
    assert run_record.bound_concern(ITEM) is None


def test_every_refusal_adopt_made_before_it_still_makes_and_none_of_them_binds(
        tmp_path, monkeypatch):
    concern = _desk(tmp_path / "desk", tmp_path / "bindings", tmp_path, monkeypatch)
    _seed()
    bound = []
    monkeypatch.setattr(threads, "bind_key", bound.append)

    with pytest.raises(ValueError, match="no thread file for slug"):
        threads.adopt("never-opened", ITEM)

    threads.open_thread(ITEM)
    with pytest.raises(ValueError, match="a thread already exists"):
        threads.adopt(SLUG, ITEM)
    # An item thread with no slug behind it is the same refusal, never a quiet binding.
    with pytest.raises(ValueError, match="a thread already exists"):
        threads.adopt("never-opened", ITEM)
    threads.thread_path(ITEM).unlink()

    threads.prompt_folder(ITEM).mkdir(parents=True)
    with pytest.raises(ValueError, match="already has a prompt folder"):
        threads.adopt(SLUG, ITEM)
    threads.prompt_folder(ITEM).rmdir()

    for bad in ("../escaped", "con", ""):
        with pytest.raises(ValueError):
            threads.adopt(SLUG, bad)
        with pytest.raises(ValueError):
            threads.adopt(bad, ITEM)

    assert bound == []
    assert sorted(_files(concern)) == ["concern.json", "threads/%s.md" % SLUG,
                                       "threads/%s/2026-12-01.md" % SLUG]


@pytest.mark.parametrize("with_prompts", [True, False])
def test_a_first_time_success_leaves_byte_for_byte_what_the_old_order_left(
        tmp_path, monkeypatch, with_prompts):
    now = _desk(tmp_path / "now" / "desk", tmp_path / "now" / "bindings", tmp_path,
                monkeypatch)
    _seed(with_prompts)
    threads.adopt(SLUG, ITEM)
    now_bound = run_record.bound_concern(ITEM)

    was = _desk(tmp_path / "was" / "desk", tmp_path / "was" / "bindings", tmp_path,
                monkeypatch)
    _seed(with_prompts)
    _adopt_as_it_was(SLUG, ITEM)

    assert now != was
    left = _files(now)
    expected = ["concern.json", "threads/%s.md" % ITEM]
    if with_prompts:
        expected.append("threads/%s/2026-12-01.md" % ITEM)
    assert sorted(left) == expected
    assert left == _files(was)
    stores = _files(tmp_path / "now" / "bindings")
    assert sorted(stores) == [run_record.BINDINGS_NAME]
    assert stores == _files(tmp_path / "was" / "bindings")
    assert now_bound == run_record.bound_concern(ITEM) == "garden"
    # The session marker each desk keeps beside its concerns is the same as well.
    assert (_files(tmp_path / "now" / "desk" / ".active")
            == _files(tmp_path / "was" / "desk" / ".active"))
