"""post_brief: the note is linted and checked before anything is asked of the tracker, the
item is read before any mention is looked up, and a dry run posts nothing."""

import pytest

import ado_read
import ado_write
import post_brief

GUID = "7a9684c1-dee6-6af8-941d-b0166898cfbc"
OWNED = {"id": 94050, "project": "Axis Code", "type": "User Story",
         "fields": {"System.Title": "A title", "System.State": "Active",
                    "System.AssignedTo": {"uniqueName": "jon.eberly@sevencorners.com"}}}
NOTE = ("The report counted some policies twice when a & b < c held, so the total read 412.\n"
        "\n"
        "From Monday it reads 398, and nothing else on the page moves.\n")


@pytest.fixture
def calls(monkeypatch):
    """Records what reached the tracker. Identity lookups answer with one person, item
    reads answer with an item Jon owns, and a post is recorded and answered as stored."""
    seen = {"requests": [], "reads": [], "posts": []}

    def request(url, tok, **kwargs):
        seen["requests"].append(url)
        if "_apis/identities" in url:
            return {"count": 1, "value": [{"id": GUID, "providerDisplayName": "Jon Eberly"}]}
        raise AssertionError("unexpected request %s" % url)

    def read_item(item, check_owner=True):
        seen["reads"].append(item)
        return OWNED

    def post_comment(item, text, max_chars=None):
        seen["posts"].append((item, text))
        return {"id": 11, "text": text}

    monkeypatch.setattr(ado_read, "token", lambda: "t")
    monkeypatch.setattr(ado_read, "request", request)
    monkeypatch.setattr(ado_read, "read_item", read_item)
    monkeypatch.setattr(ado_write, "post_comment", post_comment)
    return seen


def note_file(tmp_path, text=NOTE):
    path = tmp_path / "note.txt"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_a_dry_run_prints_the_html_and_posts_nothing(tmp_path, calls, capsys):
    assert post_brief.main(["--id", "94050", "--file", note_file(tmp_path),
                            "--mention", "jon.eberly@sevencorners.com", "--dry-run"]) == 0
    out = capsys.readouterr().out
    anchor = ado_write.mention_html(GUID, "Jon Eberly")
    html = ("<div>%s The report counted some policies twice when a &amp; b &lt; c held, so "
            "the total read 412.</div><div><br></div><div>From Monday it reads 398, and nothing else on the "
            "page moves.</div>" % anchor)
    assert html in out.splitlines()
    assert "mention jon.eberly@sevencorners.com -> Jon Eberly %s" % GUID in out
    assert "dry run, nothing posted" in out
    assert calls["posts"] == []
    assert calls["reads"] == [94050]


def test_without_mentions_no_identity_is_looked_up(tmp_path, calls, capsys):
    post_brief.main(["--id", "94050", "--file", note_file(tmp_path), "--dry-run"])
    assert calls["requests"] == []
    assert "<div>The report counted" in capsys.readouterr().out


def test_a_post_sends_the_html_and_says_what_landed(tmp_path, calls, capsys):
    post_brief.main(["--id", "94050", "--file", note_file(tmp_path),
                     "--mention", "jon.eberly@sevencorners.com"])
    assert len(calls["posts"]) == 1
    item, text = calls["posts"][0]
    assert item == 94050 and text.startswith('<div><a href="#" data-vss-mention="version:2.0,')
    assert text.count("<div>") == 3 and text.count("<div><br></div>") == 1
    out = capsys.readouterr().out
    assert "posted comment 11, %d visible characters" % ado_write.visible_length(text) in out


def test_chat_markup_in_the_note_is_refused_before_anything_is_asked(tmp_path, calls):
    for leaked in ("{{short|long}} and more.\n", "An end that leaked }}.\n"):
        with pytest.raises(SystemExit) as stopped:
            post_brief.main(["--id", "94050", "--file", note_file(tmp_path, leaked),
                             "--mention", "jon.eberly@sevencorners.com"])
        assert "{{ or }}" in str(stopped.value)
    assert calls == {"requests": [], "reads": [], "posts": []}


def test_a_note_that_fails_the_lint_is_refused_before_anything_is_asked(tmp_path, calls):
    flagged = "The load ran twice %s so I keyed it.\n" % chr(0x2014)
    with pytest.raises(SystemExit) as stopped:
        post_brief.main(["--id", "94050", "--file", note_file(tmp_path, flagged),
                         "--mention", "jon.eberly@sevencorners.com"])
    assert "plain prose" in str(stopped.value)
    assert calls == {"requests": [], "reads": [], "posts": []}


def test_an_item_someone_else_owns_is_refused_before_any_mention_is_looked_up(
        tmp_path, calls, monkeypatch):
    def not_owned(item, check_owner=True):
        calls["reads"].append(item)
        ado_read.assert_owned({"System.AssignedTo": {"uniqueName": "someone@else.com"}}, item)
    monkeypatch.setattr(ado_read, "read_item", not_owned)
    with pytest.raises(SystemExit) as stopped:
        post_brief.main(["--id", "94050", "--file", note_file(tmp_path),
                         "--mention", "jon.eberly@sevencorners.com"])
    assert "someone@else.com" in str(stopped.value)
    assert calls["requests"] == [] and calls["posts"] == []


def test_with_no_tracker_it_says_so_and_stops(tmp_path, calls, monkeypatch):
    monkeypatch.setattr(ado_read, "TRACKER_KIND", "none")
    with pytest.raises(SystemExit) as stopped:
        post_brief.main(["--id", "94050", "--file", note_file(tmp_path), "--dry-run"])
    assert str(stopped.value) == post_brief.NO_TRACKER
    assert calls == {"requests": [], "reads": [], "posts": []}


def test_an_empty_note_is_refused(tmp_path, calls):
    with pytest.raises(SystemExit) as stopped:
        post_brief.main(["--id", "94050", "--file", note_file(tmp_path, "\n\n  \n")])
    assert "empty" in str(stopped.value)
    assert calls == {"requests": [], "reads": [], "posts": []}


def test_each_paragraph_is_escaped_into_a_div_with_the_anchors_first():
    assert post_brief.build_html(["a < b", "c"], []) == "<div>a &lt; b</div><div><br></div><div>c</div>"
    assert post_brief.build_html(["a"], ["<x>", "<y>"]) == "<div><x> <y> a</div>"


def test_crlf_and_blank_lines_with_spaces_separate_paragraphs(tmp_path):
    path = tmp_path / "n.txt"
    path.write_bytes(b"\xef\xbb\xbfFirst.\r\n  \r\nSecond.\r\n")
    _text, parts = post_brief.read_note(str(path))
    assert parts == ["First.", "Second."]
