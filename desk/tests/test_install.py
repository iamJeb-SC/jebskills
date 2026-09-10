"""The installer's six paths, exercised against temporary directories.

The real target is C:\\Users\\jon.eberly\\.claude\\skills\\desk, which these tests
never touch. install() takes both paths as parameters so every path through it can
be driven somewhere disposable instead.
"""

import os
import pytest

import install


def _source(tmp_path):
    src = tmp_path / "repo" / "_Tooling" / "desk"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("desk", encoding="utf-8")
    return src


def test_clean_install_creates_a_junction_at_the_link(tmp_path):
    src = _source(tmp_path)
    link = tmp_path / "skills" / "desk"
    link.parent.mkdir(parents=True)

    assert install.install(src, link) == "created"
    assert link.is_junction()
    assert install.link_target(link) == src
    assert (link / "SKILL.md").read_text(encoding="utf-8") == "desk"


def test_second_run_over_the_right_link_reports_it_and_changes_nothing(tmp_path):
    src = _source(tmp_path)
    link = tmp_path / "skills" / "desk"
    link.parent.mkdir(parents=True)
    install.install(src, link)
    before = os.readlink(str(link))

    assert install.install(src, link) == "already linked"
    assert os.readlink(str(link)) == before


def test_a_real_directory_at_the_link_is_refused_not_replaced(tmp_path):
    src = _source(tmp_path)
    link = tmp_path / "skills" / "desk"
    link.mkdir(parents=True)
    (link / "someone_elses_work.md").write_text("keep me", encoding="utf-8")

    with pytest.raises(SystemExit) as e:
        install.install(src, link)
    assert "already exists and is a directory" in str(e.value)
    assert (link / "someone_elses_work.md").read_text(encoding="utf-8") == "keep me"


def test_a_file_at_the_link_is_refused_not_replaced(tmp_path):
    src = _source(tmp_path)
    link = tmp_path / "skills" / "desk"
    link.parent.mkdir(parents=True)
    link.write_text("not a skill", encoding="utf-8")

    with pytest.raises(SystemExit) as e:
        install.install(src, link)
    assert "already exists and is a file" in str(e.value)
    assert link.read_text(encoding="utf-8") == "not a skill"


def test_a_link_pointing_somewhere_else_is_refused_and_left_alone(tmp_path):
    src = _source(tmp_path)
    other = tmp_path / "somewhere_else"
    other.mkdir()
    link = tmp_path / "skills" / "desk"
    link.parent.mkdir(parents=True)
    install.make_junction(other, link)

    with pytest.raises(SystemExit) as e:
        install.install(src, link)
    assert "already a link to" in str(e.value)
    assert install.link_target(link) == other


def test_a_missing_skills_parent_is_created_rather_than_a_failure(tmp_path):
    src = _source(tmp_path)
    link = tmp_path / "never_made" / "skills" / "desk"
    assert not link.parent.exists()

    assert install.install(src, link) == "created"
    assert install.link_target(link) == src


def test_a_source_that_is_not_a_directory_is_refused_before_anything_is_written(tmp_path):
    missing = tmp_path / "repo" / "_Tooling" / "desk"
    link = tmp_path / "skills" / "desk"

    with pytest.raises(SystemExit) as e:
        install.install(missing, link)
    assert "is not a directory" in str(e.value)
    assert not link.parent.exists()
