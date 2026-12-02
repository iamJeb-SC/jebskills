"""The first word of free text, and which words the intake text lets the run try as a key.

With no tracker, reference/free-text-intake.md tells the run to see whether the text opens
with a key that already has a notes file or a record. Both lookups check the key with
run_record's own rule for a record name and raise ValueError on anything else, and ordinary
text opens with words that are not keys: a bracket, a file name with a comma after it, a
hash and a number. The text now says which first words are tried at all. These tests hold
that wording to what the code does, so the two cannot drift apart.

The notes file door is exercised in a child pinned to a machine with no site file, the way
test_tracker.py does it, because the door works out whether there is a tracker as it loads.
"""

import json
import re
from pathlib import Path

import pytest

import run_record

from . import pinned

WORK = Path(__file__).resolve().parent.parent
INTAKE = WORK / "reference" / "free-text-intake.md"

THE_RULE = ("Only a first word made of lower case letters, digits and hyphens, starting with "
            "a letter or digit, is tried as a key")

# The rule above, written as the pattern it describes.
TRIED = re.compile(r"[a-z0-9][a-z0-9-]*")

# First words the text names as never tried, and more that ordinary text opens with.
NAMED_IN_THE_TEXT = ("(rename", "notes.py,", "#12")
NEVER_TRIED = NAMED_IN_THE_TEXT + ("-v", "--force", "Fix", "fix:", "\"quoted", "a/b", "it's",
                                   "notes.py", "under_score", "caf\xe9", "..")
TRIED_WORDS = ("fix", "94266", "94271-pmweight", "axis-bridge-hardening", "note-12", "a",
               "mend-the-fence-2", "0094268", "a-", "a--b")
# Words the code refuses, which is every word the text names and the two a hyphen leads.
REFUSED_BY_THE_CODE = NAMED_IN_THE_TEXT + ("-v", "--force", "fix:", "a/b", "it's", "..")

PROBE = r"""
import json
import tracker

out = {"tracked": tracker.tracked(), "raised": {}, "exists": {}}
for word in json.loads(sys.argv[1]):
    try:
        tracker.read_item(word)
        out["raised"][word] = None
    except ValueError as err:
        out["raised"][word] = str(err)
for word in json.loads(sys.argv[2]):
    out["exists"][word] = tracker.read_item(word)["exists"]
out["made"] = tracker.create_item(None, "Note", sys.argv[3], "")
out["made_exists"] = tracker.read_item(out["made"])["exists"]
print("RESULT " + json.dumps(out))
"""


def intake():
    return INTAKE.read_text(encoding="utf-8")


def test_the_intake_text_says_which_first_words_are_tried():
    said = intake()
    assert said.count(THE_RULE) == 1
    assert "`ValueError`" in said and "is not a usable record name" in said
    for word in NAMED_IN_THE_TEXT:
        assert "`%s`" % word in said, word
    assert "a first word of any other shape included, is the seed" in said
    # The rule comes before the two calls it guards, in the paragraph about no tracker.
    paragraph = [part for part in said.split("\n\n") if THE_RULE in part][0]
    assert paragraph.startswith("With no tracker")
    assert paragraph.index(THE_RULE) < paragraph.index('`tracker.read_item(key)["exists"]`')
    assert paragraph.index(THE_RULE) < paragraph.index("`run_record.load(key)`")


@pytest.mark.parametrize("word", REFUSED_BY_THE_CODE)
def test_a_word_the_code_refuses_is_never_one_the_text_tries(word, tmp_path, monkeypatch):
    monkeypatch.setattr(run_record, "RUNS_DIR", tmp_path / "runs")
    assert not TRIED.fullmatch(word)
    with pytest.raises(ValueError, match="is not a usable record name"):
        run_record.load(word)


@pytest.mark.parametrize("word", TRIED_WORDS)
def test_a_word_the_text_tries_never_raises_from_the_record_lookup(word, tmp_path,
                                                                    monkeypatch):
    monkeypatch.setattr(run_record, "RUNS_DIR", tmp_path / "runs")
    assert TRIED.fullmatch(word)
    assert run_record.load(word) == {}


def test_the_record_rule_allows_every_word_of_the_tried_shape():
    """Whatever its length: each character the text allows, the code allows in that place."""
    for first in "az09":
        assert run_record._key(first) == first
    for char in "abcxyz0189-":
        assert run_record._key("a" + char) == "a" + char
        assert run_record._key("a" + char * 60) == "a" + char * 60
    # Two dots are the one thing the code refuses beyond its pattern, and the tried shape
    # has no dot to make them with.
    assert "." not in TRIED.pattern


@pytest.mark.parametrize("word", NEVER_TRIED)
def test_a_word_the_text_keeps_back_is_outside_the_tried_shape(word):
    assert not TRIED.fullmatch(word)


def test_the_notes_lookup_raises_on_the_named_words_and_not_on_a_tried_one(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    pin = pinned.write_pin(tmp_path, {}, home)
    seen = pinned.result_of(pinned.run_code(
        PROBE, pin, home, args=[json.dumps(list(REFUSED_BY_THE_CODE)),
                                json.dumps(list(TRIED_WORDS)),
                                "Fix the Login page, v2!"]))
    assert seen["tracked"] is False
    for word in REFUSED_BY_THE_CODE:
        assert "is not a usable record name" in seen["raised"][word], word
    # A tried word that names nothing answers no and raises nothing, so it is the seed.
    assert seen["exists"] == {word: False for word in TRIED_WORDS}
    # A key the door cuts for a new notes file is of the tried shape, so text that opens
    # with it later is found.
    assert seen["made"] == "fix-the-login-page-v2"
    assert TRIED.fullmatch(seen["made"]) and seen["made_exists"] is True


def test_the_code_accepts_more_than_the_text_tries():
    """The two rules differ on purpose, and this is where they do.

    A record name may also hold capitals, dots and underscores. The text leaves those out:
    a key the notes file door cuts is lower case words joined by hyphens, and Windows
    compares file names without regard to case, so a capitalised first word such as Fix
    would open the notes file of the key fix.
    """
    for word in ("Fix", "notes.py", "under_score", "A.b_c-9"):
        assert run_record._key(word) == word
        assert not TRIED.fullmatch(word)
