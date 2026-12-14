"""The mention helpers: the anchor that notifies a person, the identity lookup behind it,
and post_comment taking a body that carries one."""

from unittest import mock

import pytest

import ado_read
import ado_write

GUID = "7a9684c1-dee6-6af8-941d-b0166898cfbc"
ANCHOR = '<a href="#" data-vss-mention="version:2.0,%s">@Jon Eberly</a>' % GUID


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test reached Azure DevOps over HTTP")
    monkeypatch.setattr(ado_read, "request", refuse)
    monkeypatch.setattr(ado_read, "token", refuse)


def test_the_anchor_is_the_measured_form():
    assert ado_write.mention_html(GUID, "Jon Eberly") == ANCHOR


def test_the_name_is_escaped():
    assert ado_write.mention_html(GUID, "A & B <C>") == (
        '<a href="#" data-vss-mention="version:2.0,%s">@A &amp; B &lt;C&gt;</a>' % GUID)


def test_a_guid_of_the_wrong_shape_is_refused():
    with pytest.raises(SystemExit):
        ado_write.mention_html('x" onclick="y', "Jon Eberly")


def test_the_identity_host_for_both_org_forms():
    assert (ado_read.vssps_base("https://sevencorners.visualstudio.com/")
            == "https://sevencorners.vssps.visualstudio.com")
    assert (ado_read.vssps_base("https://dev.azure.com/someorg/")
            == "https://vssps.dev.azure.com/someorg")
    assert (ado_read.vssps_base("https://dev.azure.com/someorg")
            == "https://vssps.dev.azure.com/someorg")
    for odd in ("https://example.com/", "http://sevencorners.visualstudio.com/",
                "https://dev.azure.com/", "https://a.b.visualstudio.com/"):
        with pytest.raises(SystemExit):
            ado_read.vssps_base(odd)


def lookup(value, email="jon.eberly@sevencorners.com"):
    seen = []

    def answer(url, tok, **kwargs):
        seen.append(url)
        return {"count": len(value), "value": value}

    with mock.patch.object(ado_read, "token", return_value="t"), \
            mock.patch.object(ado_read, "request", side_effect=answer):
        return ado_read.identity(email), seen


def test_identity_takes_the_one_match():
    found, seen = lookup([{"id": GUID, "providerDisplayName": "Jon Eberly"}])
    assert found == {"id": GUID, "name": "Jon Eberly"}
    assert seen == ["https://sevencorners.vssps.visualstudio.com/_apis/identities?"
                    "searchFilter=General&filterValue=jon.eberly%40sevencorners.com"
                    "&queryMembership=None&api-version=7.1"]


def test_identity_refuses_no_match():
    with pytest.raises(SystemExit) as stopped:
        lookup([], "nobody@sevencorners.com")
    assert "nobody@sevencorners.com" in str(stopped.value) and "found 0" in str(stopped.value)


def test_identity_refuses_two_matches():
    two = [{"id": GUID, "providerDisplayName": "Jon Eberly"},
           {"id": GUID.replace("7", "8"), "providerDisplayName": "Jon Eberly"}]
    with pytest.raises(SystemExit) as stopped:
        lookup(two)
    assert "jon.eberly@sevencorners.com" in str(stopped.value) and "found 2" in str(stopped.value)


def post(text, stored):
    with mock.patch.object(ado_read, "read_item", return_value={"project": "Axis Code"}), \
            mock.patch.object(ado_read, "token", return_value="t"), \
            mock.patch.object(ado_read, "request", return_value=stored) as request:
        return ado_write.post_comment(94050, text), request


BODY = ("<div>%s The report now counts each policy once, so the total drops from 412 "
        "to 398.</div><div>Nothing else on the page moves.</div>" % ANCHOR)


def test_an_anchor_in_the_body_does_not_trip_the_lint():
    landed, request = post(BODY, {"id": 7, "text": BODY})
    assert landed == {"id": 7, "text": BODY}
    request.assert_called_once()


def test_rewritten_markup_with_the_same_visible_text_is_not_truncated():
    stored = BODY.replace('<a href="#" ', '<a href="#" rel="noopener noreferrer" ').replace(
        "<div>", '<div style="">')
    assert len(stored) > len(BODY)
    shorter = BODY.replace(' data-vss-mention="version:2.0,%s"' % GUID, "")
    assert len(shorter) < len(BODY)
    for markup in (stored, shorter):
        landed, _ = post(BODY, {"id": 7, "text": markup})
        assert landed["id"] == 7


def test_text_that_lost_its_end_is_still_truncated():
    with pytest.raises(SystemExit) as stopped:
        post(BODY, {"id": 7, "text": BODY[:BODY.index("Nothing")]})
    assert "truncated" in str(stopped.value)


def test_the_lint_still_reads_plain_text_and_blocks_on_it():
    with pytest.raises(SystemExit) as stopped:
        post("The load ran twice %s so I keyed it." % chr(0x2014), {"text": "x"})
    assert "plain prose" in str(stopped.value)


def test_a_lint_finding_inside_markup_is_still_found():
    with pytest.raises(SystemExit):
        post("<div>The load ran twice %s so I keyed it.</div>" % chr(0x2014), {"text": "x"})
