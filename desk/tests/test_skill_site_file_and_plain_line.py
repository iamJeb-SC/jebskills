"""Three things the desk's skill text has to say to a reader on a machine set up by hand.

A site file that is not there. The installer writes it on every machine, with a site
folder or without one, and the tooling root the text tells its reader to read is a key in
it, so a missing file means the installer was never run. The text used to treat it as a
machine with no tracker. It now stops and tells Jon what to run.

Which place a plain session starts in. dispatch.plain_line refuses a call that names both
a group and a working directory, or neither, and the step that names it said nothing
about either.

A desk root with no remote. The check and the close commit the concern, and the text
already kept the push for a root that has an origin, which these tests hold in place.
"""

import re
from pathlib import Path

import pytest

import dispatch

DESK = Path(__file__).resolve().parent.parent
SKILL = DESK / "SKILL.md"

TOOLING_SENTENCE = (
    "`<tooling>` stands for the tooling folder: read `install.tooling_root` from "
    "`~/.claude/hooks/work/site.json` once and write the literal absolute path in every "
    "command, because the gate refuses a command whose path holds a variable.")
STOP_SENTENCE = ("If that file is missing, stop and tell Jon to run `install.py` at the top "
                 "of this skill's repository.")
DESK_ROOT_SENTENCE = (
    "`<desk-root>` is written out the same way: it is `desk.root` in that file, or the "
    "`desk` folder under the home folder when that key is null.")
TRACKER_SENTENCE = "A tracker is configured unless `tracker.kind` there is `none` or absent."
PLAIN_SENTENCE = ("Pass exactly one of `group`, a worktree group's node id, and `cwd`, an "
                  "absolute directory.")
PUSH_SENTENCE = ('Push with `git -C "<desk-root>" push` only when `git -C "<desk-root>" '
                 'remote` lists `origin`.')

# What the file may weigh as it sits in a Windows checkout, with CRLF line ends, measured
# after the rarely run branches moved into reference/ on 2026-12-10.
SKILL_BYTES = 34516


def text():
    return skill_and_reference_text(DESK)


def skill_and_reference_text(desk):
    """SKILL.md followed by every reference file a trigger line in it names, in the order
    named. A block moved out of SKILL.md into the file its trigger reads is still held to
    what it says, and a trigger naming a file that is not there fails the read."""
    said = (desk / "SKILL.md").read_text(encoding="utf-8")
    named = dict.fromkeys(re.findall(r"`reference/([A-Za-z0-9_-]+\.md)`", said))
    return "\n\n".join([said] + [(desk / "reference" / name).read_text(encoding="utf-8")
                                  for name in named])


def test_a_missing_site_file_is_a_stop_and_the_two_placeholders_read_as_they_did():
    said = text()
    assert said.count(STOP_SENTENCE) == 1
    assert " ".join([TOOLING_SENTENCE, STOP_SENTENCE, DESK_ROOT_SENTENCE,
                     TRACKER_SENTENCE]) + "\n" in said
    assert said.count(TOOLING_SENTENCE) == 1 and said.count(DESK_ROOT_SENTENCE) == 1


def test_no_tracker_is_only_what_the_tracker_key_says():
    said = text()
    assert said.count(TRACKER_SENTENCE) == 1
    assert "the file is missing" not in said
    # The stop is the only place the text speaks of the site file being missing.
    assert said.count("file is missing") == 1


def test_the_installer_the_stop_names_is_at_the_top_of_the_repository():
    """The control for the sentence: the file it sends Jon to is really there."""
    assert (DESK.parent / "install.py").is_file()


def test_the_plain_session_step_says_which_place_to_pass():
    said = text()
    assert said.count(PLAIN_SENTENCE) == 1
    step = [part for part in said.split("\n\n") if "dispatch.plain_line" in part]
    assert len(step) == 1 and step[0].endswith(PLAIN_SENTENCE)


def test_the_plain_line_refuses_what_the_text_rules_out_and_takes_what_it_names(tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text("# brief\n", encoding="utf-8")
    common = {"model": "opus", "request_id": "plain-1", "desk": "desk-20"}
    with pytest.raises(ValueError, match="pass exactly one of group and cwd"):
        dispatch.plain_line(brief, **common)
    with pytest.raises(ValueError, match="pass exactly one of group and cwd"):
        dispatch.plain_line(brief, group="group-mw1b-a38e101c", cwd=tmp_path, **common)
    in_a_group = dispatch.plain_line(brief, group="group-mw1b-a38e101c", **common)
    assert " --group group-mw1b-a38e101c " in in_a_group and "--cwd" not in in_a_group
    in_a_folder = dispatch.plain_line(brief, cwd=tmp_path, **common)
    assert ' --cwd "%s" ' % tmp_path.as_posix() in in_a_folder
    assert "--group" not in in_a_folder
    # The directory has to be absolute, as the text says.
    with pytest.raises(ValueError):
        dispatch.plain_line(brief, cwd="some/relative/folder", **common)


def test_the_push_is_kept_for_a_root_that_has_an_origin():
    said = text()
    assert said.count(PUSH_SENTENCE) == 1
    close = said[said.index("\n## The close"):said.index("\n## Releasing a hands item")]
    assert PUSH_SENTENCE in close
    # The check step makes the same commit and push by pointing at the close, so the one
    # guard covers both and no second push is spelled anywhere.
    check = said[said.index("`/desk check` re-reads"):
                 said.index("`/desk close` closes the concern, not")]
    assert 'commit and push the concern as "The close" does' in check
    assert said.count('git -C "<desk-root>" push') == 1


def test_the_skill_text_fits_its_ceiling_as_a_windows_checkout_holds_it():
    data = SKILL.read_bytes().replace(b"\r\n", b"\n")
    assert len(data.replace(b"\n", b"\r\n")) <= SKILL_BYTES
