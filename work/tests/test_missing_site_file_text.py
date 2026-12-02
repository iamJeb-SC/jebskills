"""What /work's skill text says about a site file that is not there.

The installer writes the site file on every machine, with a site folder or without one,
and the tooling root the skill tells its reader to read is a key in that file. So a
missing file is not a machine with no tracker: it is an install that was never run, and
there is no tooling root to read. The text used to fold the two together. It now stops on
a missing file and tells Jon what to run, and no tracker is only what the tracker key says.
"""

from pathlib import Path

WORK = Path(__file__).resolve().parent.parent
SKILL = WORK / "SKILL.md"

TOOLING_SENTENCE = (
    "`<tooling>` stands for the tooling folder: read `install.tooling_root` from "
    "`~/.claude/hooks/work/site.json` once and write the literal absolute path in every "
    "command, because the gate refuses a command whose path holds a variable.")
STOP_SENTENCE = ("No such file: stop and tell Jon to run `install.py` at the top of this "
                 "skill's repository.")
NO_TRACKER_OPENING = ("No tracker: when `tracker.kind` in that site file is `none` or absent, "
                      "the key is a slug, ")


def text():
    return SKILL.read_text(encoding="utf-8")


def test_a_missing_site_file_is_a_stop_said_once_straight_after_the_placeholder():
    said = text()
    assert said.count(STOP_SENTENCE) == 1
    assert TOOLING_SENTENCE + " " + STOP_SENTENCE + "\n" in said
    # It is said before the first section, where the placeholder is.
    assert STOP_SENTENCE in said.split("\n## ", 1)[0]


def test_no_tracker_is_only_what_the_tracker_key_says():
    said = text()
    assert said.count(NO_TRACKER_OPENING) == 1
    for folded in ("the file is missing", "or the file is missing", "file is absent"):
        assert folded not in said, folded
    # The only place the text speaks of the file being missing is the stop.
    assert said.count("No such file") == 1 and said.count("is missing") == 0


def test_the_installer_the_stop_names_is_at_the_top_of_the_repository():
    """The control for the sentence: the file it sends Jon to is really there."""
    assert (WORK.parent / "install.py").is_file()
    assert not (WORK / "install.py").exists()
