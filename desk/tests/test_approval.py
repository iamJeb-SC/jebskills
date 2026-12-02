import datetime as dt
import json

import pytest

import preprod_store

import approval
import dispatch
import impact
import threads


NEAR = (dt.date.today() + dt.timedelta(days=30)).isoformat()
NEXT = (dt.date.today() + dt.timedelta(days=40)).isoformat()


def _declare_expiring_today(schema, note):
    threads.declare_preproduction("sdproddw", schema, dt.date.today().isoformat(), note)


def _tomorrow(monkeypatch):
    """Move the store's clock forward a day, so a declaration made for today has expired."""
    monkeypatch.setattr(preprod_store, "_today",
                        lambda: dt.date.today() + dt.timedelta(days=1))


@pytest.fixture(autouse=True)
def concern(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "DESK_ROOT", tmp_path / "desk")
    monkeypatch.setattr(threads, "_ACTIVE", None)
    repo = tmp_path / "checkout"
    repo.mkdir()
    return threads.open_concern("testdesk", repo)


FULL = {
    "item": "94999", "concern": "testdesk", "station": "work-94999",
    "classes": ["prod-write"],
    "object": {"host": "hostA", "schema": "dbo", "name": "vw_Thing"},
    "before": "old definition", "after": "new definition",
    "deliverable": "the Thing report", "commands": ["run one", "run two <x> & y"],
    "untouched": ["table T"], "on_decline": "nothing changes", "undo": "alter back",
    "readers": {"count": 2, "names": ["Report A", "Report B"], "verdict": "readers"},
}
HEADINGS = ["What is being changed", "Readers", "The deliverable it serves",
            "The exact commands", "What is not touched", "If I decline", "How to undo"]


def test_full_ask_renders_every_section_in_order_and_command():
    page = approval.render(FULL)
    positions = [page.index(h) for h in HEADINGS]
    assert positions == sorted(positions)
    assert "run one" in page and "run two" in page
    assert "Report A" in page and "approve 94999" in page
    assert "work-94999" in page


def test_missing_keys_render_not_stated():
    page = approval.render({})
    assert page.count("not stated") >= 6
    for h in HEADINGS:
        assert h in page


def test_reader_verdicts():
    none = approval.render({"readers": {"count": 0, "names": [], "verdict": "none"}})
    assert "no report facing reader in the catalog closure" in none
    unm = approval.render({"readers": {"count": 0, "names": [], "verdict": "unmeasured"}})
    assert "closure could not be measured, treated as production" in unm


def test_angle_bracket_in_command_is_escaped():
    page = approval.render(FULL)
    assert "run two &lt;x&gt; &amp; y" in page
    assert "<x>" not in page


def test_page_has_no_script_or_external_resource():
    page = approval.render(FULL)
    assert "<script" not in page and "http" not in page


def test_write_creates_folder_and_file(tmp_path):
    path = approval.write(FULL)
    assert path.startswith(str(tmp_path / "desk" / "testdesk" / "approvals"))
    assert "94999-" in path and path.endswith(".html")
    assert "What is being changed" in open(path, encoding="utf-8").read()


def test_write_falls_back_to_key(tmp_path):
    path = approval.write({"key": "rpm-thing", "classes": ["prod-write"]})
    assert "rpm-thing-" in path


def test_show_line_quotes_path():
    line = approval.show_line("C:/a b/c.html")
    assert line.startswith('sh "C:\\Users\\jon.eberly\\AppData\\Roaming\\node-terminal'
                           '\\canvas-control\\nodeterm.sh" show-web --file ')
    assert line.endswith('"C:/a b/c.html"')


def test_declare_replace_expire_retract(monkeypatch):
    today = dt.date.today()
    threads.declare_preproduction("sdproddw", "stg", NEAR, "first")
    threads.declare_preproduction("SDPRODDW", "STG", NEXT, "second")
    got = threads.preproduction()
    assert len(got) == 1 and got[0]["note"] == "second" and got[0]["expired"] is False
    assert got[0]["at"].startswith(today.isoformat())
    _declare_expiring_today("x", "old")
    _tomorrow(monkeypatch)
    assert [e["expired"] for e in threads.preproduction()] == [False, True]
    assert threads.retract_preproduction("sdproddw", "x") is True
    assert threads.retract_preproduction("sdproddw", "x") is False
    with pytest.raises(ValueError):
        threads.declare_preproduction("h", "s", "next week", "n")


def test_old_concern_json_without_key_reads(tmp_path):
    meta = threads.root() / "concern.json"
    data = json.loads(meta.read_text(encoding="utf-8"))
    assert "preproduction" not in data
    assert threads.preproduction() == []
    assert threads.concern() == "testdesk"


def test_brief_carries_concern_and_production_block(monkeypatch):
    threads.declare_preproduction("sdproddw", "stg", NEAR, "scratch area")
    _declare_expiring_today("old", "gone")
    _tomorrow(monkeypatch)
    text = dispatch.assemble("94999", "do it", [], [], [])
    assert "\nconcern: testdesk\n" in text
    assert text.index("## House constraints") < text.index("## Production")
    assert text.index("## Production") < text.index("## Files this run owns")
    assert "sdproddw stg is pre-production until %s:" % NEAR + " scratch area" in text
    assert "sdproddw old is pre" not in text


def test_brief_says_no_declarations():
    assert "no declarations" in dispatch.assemble("94999", "do it", [], [], [])


def test_readers_names_and_verdict(monkeypatch):
    def fake(o, t, csv_path):
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            fh.write("Object,IsReportFacing\nB,1\nC,0\nA,1\n")
        return (2, False)
    monkeypatch.setattr(impact, "_run_script", fake)
    got = impact.readers("dbo.X")
    assert got["names"] == ["B", "A"] and got["verdict"] == "readers"
    monkeypatch.setattr(impact, "_run_script", lambda o, t, c: (0, False))
    assert impact.readers("dbo.X")["verdict"] == "none"
    monkeypatch.setattr(impact, "_run_script", lambda o, t, c: (0, True))
    assert impact.readers("dbo.X")["verdict"] == "unmeasured"


def test_f1_host_and_schema_normalised_and_refused():
    entry = threads.declare_preproduction(" SDPRODDW.database.windows.net", "[Stg]",
                                          NEAR, "n")
    assert entry["host"] == "sdproddw" and entry["schema"] == "stg"
    with pytest.raises(ValueError, match="only sdproddw"):
        threads.declare_preproduction("prddb09", "dbo", NEAR, "n")
    with pytest.raises(ValueError, match="cust"):
        threads.declare_preproduction("sdproddw", "[cust]", NEAR, "n")


def test_f2_production_block_states_the_gate():
    text = dispatch.assemble("1", "t", [], [], [])
    assert "Only sdproddw is relaxed by readers" in text
    assert "readers always win" in text


def test_f3_same_second_writes_do_not_overwrite():
    a = approval.write({"item": "1", "before": "first", "classes": ["prod-write"]})
    b = approval.write({"item": "1", "before": "second", "classes": ["prod-write"]})
    assert a != b and b.endswith("-2.html")
    assert "first" in open(a, encoding="utf-8").read()


def test_f4_string_commands_render():
    page = approval.render({"commands": "one command", "untouched": "table T",
                            "classes": "prod-write"})
    assert "<pre>one command</pre>" in page and "<pre>table T</pre>" in page
    assert "asks for prod-write" in page


def test_f5_multiline_text_in_pre():
    page = approval.render({"before": "line1\nline2"})
    assert "<pre>line1\nline2</pre>" in page


def test_f6_top_line_uses_key_and_concern():
    page = approval.render({"key": "rpm-thing", "concern": "rpm"})
    assert "on item rpm-thing. Type approve rpm-thing" in page
    assert "Concern: rpm" in page
    bare = approval.render({})
    assert "Type approve" not in bare


def test_f7_assemble_without_concern_raises(monkeypatch):
    monkeypatch.setattr(threads, "_ACTIVE", None)
    monkeypatch.setattr(threads, "DESK_ROOT", threads.DESK_ROOT / "nowhere")
    with pytest.raises(RuntimeError):
        dispatch.assemble("1", "t", [], [], [])


def test_f8_concern_line_directly_under_heading():
    assert dispatch.assemble("94999", "t", [], [], []).startswith(
        "# Dispatch 94999\nconcern: testdesk\n\n")


def test_f9_empty_object_skipped_and_self_labelled(monkeypatch):
    def fake(o, t, csv_path):
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            fh.write("Object,IsReportFacing\n,1\ndbo.vw_Thing,1\n")
        return (2, False)
    monkeypatch.setattr(impact, "_run_script", fake)
    got = impact.readers("dbo.vw_Thing")
    assert got["count"] == 2 and got["names"] == ["dbo.vw_Thing"]
    page = approval.render({"object": {"host": "h", "schema": "dbo", "name": "vw_Thing"},
                            "readers": got})
    assert "dbo.vw_Thing (the object itself is report facing)" in page


def test_f10_until_normalised_and_blank_note_refused():
    with pytest.raises(ValueError):
        threads.declare_preproduction("sdproddw", "stg", NEAR.replace("-", ""), "n")
    with pytest.raises(ValueError):
        threads.declare_preproduction("sdproddw", "stg", NEAR, "   ")


def test_f11_concern_json_key_is_ignored_and_declarations_live_in_the_store():
    meta = threads.root() / "concern.json"
    data = json.loads(meta.read_text(encoding="utf-8"))
    data["preproduction"] = [{"host": "sdproddw", "schema": "stg", "until": NEAR,
                              "note": "planted"}]
    meta.write_text(json.dumps(data), encoding="utf-8")
    assert threads.preproduction() == []
    assert "planted" not in dispatch.assemble("1", "t", [], [], [])
    threads.declare_preproduction("sdproddw", "stg", NEAR, "real")
    assert json.loads(meta.read_text(encoding="utf-8"))["preproduction"][0]["note"] == "planted"
    assert [e["note"] for e in threads.preproduction()] == ["real"]
    with pytest.raises(ValueError):
        threads.retract_preproduction(None, "x")


def test_f12_show_line_uses_posix_and_refuses_unsafe():
    assert approval.show_line(r"C:\Git\desk\p.html").endswith('"C:/Git/desk/p.html"')
    with pytest.raises(ValueError):
        approval.show_line("C:/Git/$HOME/p.html")


def test_f13_long_label_capped(tmp_path):
    path = approval.write({"item": "9" * 300, "classes": ["prod-write"]})
    assert path.endswith(".html")
    assert open(path, encoding="utf-8").read().startswith("<!doctype")


@pytest.mark.parametrize("klass", ["default-branch-push", "salesforce-write"])
def test_an_ask_for_a_class_with_no_word_is_refused_naming_the_class(klass):
    with pytest.raises(ValueError) as caught:
        approval.write(dict(FULL, classes=["prod-write", klass]))
    assert klass in str(caught.value)
    assert "no approval word exists" in str(caught.value)
    assert not (threads.root() / "approvals").exists() or not list(
        (threads.root() / "approvals").iterdir())


def test_a_class_with_no_word_is_refused_as_a_bare_string_too():
    with pytest.raises(ValueError, match="default-branch-push"):
        approval.write(dict(FULL, classes="default-branch-push"))


def test_an_ask_for_prod_write_and_azure_mutate_is_still_written():
    path = approval.write(dict(FULL, classes=["prod-write", "azure-mutate"]))
    assert "azure-mutate" in open(path, encoding="utf-8").read()


@pytest.mark.parametrize("classes", [
    "Default-Branch-Push", " default-branch-push", "default-branch-push ", "SALESFORCE-WRITE",
    "salesforce-write\n", "prod-write, default-branch-push", "prod-write;salesforce-write",
    "prod-write default-branch-push", ["Default-Branch-Push"], [" default-branch-push"],
    ["prod-write, default-branch-push"], ("default-branch-push",),
    {"default-branch-push": 1}, ["default_branch_push"]])
def test_every_spelling_of_a_class_with_no_word_is_refused(classes):
    with pytest.raises(ValueError, match="no approval word exists"):
        approval.write({"item": "94050", "classes": classes})


def test_the_singular_class_key_is_read_too():
    with pytest.raises(ValueError, match="default-branch-push"):
        approval.write({"item": "94050", "class": "default-branch-push"})
    with pytest.raises(ValueError, match="salesforce-write"):
        approval.write({"item": "94050", "classes": ["prod-write"], "class": "salesforce-write"})
    approval.write({"item": "94050", "class": "prod-write"})


@pytest.mark.parametrize("classes", [
    {"default-branch-push": True}, [["default-branch-push"]], [("salesforce-write",)],
    ["default\u2011branch\u2011push"], ["default\u2013branch\u2013push"], ["salesforce\u2010write"],
    "this run needs a default-branch-push to finish", ["(default-branch-push)"],
    ["'default-branch-push'"], ["default branch push"], ["DEFAULT-BRANCH-PUSH"],
    {"a": "default-branch-push"}, ["prod-write/default-branch-push"],
    ["default-branch-push\u200b"], b"default-branch-push", {"default-branch-push"}])
def test_the_unicode_and_nested_spellings_of_a_class_with_no_word_are_refused(classes):
    with pytest.raises(ValueError, match="no approval word exists"):
        approval.write({"item": "94050", "classes": classes})


@pytest.mark.parametrize("key", ["Classes", "CLASS", " class "])
def test_the_class_key_is_read_in_any_case(key):
    with pytest.raises(ValueError, match="no approval word exists"):
        approval.write({"item": "94050", key: "salesforce-write"})


@pytest.mark.parametrize("ask", [{"item": "1"}, {"item": "1", "classes": None},
                                 {"item": "1", "classes": []},
                                 {"item": "1", "classes": b""}, {"item": "1", "classes": set()}])
def test_an_ask_that_names_no_class_is_refused(ask):
    with pytest.raises(ValueError, match="named no class"):
        approval.write(ask)


class _Named:
    def __str__(self):
        return "prod-write"


@pytest.mark.parametrize("classes", [7, [7], ["prod-write", _Named()], _Named(), (n for n in ["prod-write"]),
                                     {"prod-write": True}])
def test_a_class_that_is_not_text_is_refused_even_when_its_str_is_a_class(classes):
    with pytest.raises(ValueError, match="not as text"):
        approval.write({"item": "94050", "classes": classes})


@pytest.mark.parametrize("name", ["defaultbranchpush", "default.branch.push", "default/branch/push",
                                  "prod-writé", "prod‏write!", "prodwrite", "azure_mutates"])
def test_a_class_the_gate_does_not_produce_is_refused_by_name(name):
    with pytest.raises(ValueError, match="not a class the gate produces|no approval word"):
        approval.write({"item": "94050", "classes": [name]})


def test_the_page_prints_the_names_the_check_read():
    path = approval.write({"item": "94050", "classes": [" Prod-Write ", "AZURE_MUTATE"]})
    page = open(path, encoding="utf-8").read()
    assert "prod-write, azure-mutate" in page
