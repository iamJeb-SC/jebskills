"""ado_write.create_child_task and ado_read.children, with the HTTP layer answered here."""

import copy

import pytest

import ado_read
import ado_write

READER = "reader@example.com"
UP = "System.LinkTypes.Hierarchy-Reverse"
DOWN = "System.LinkTypes.Hierarchy-Forward"


def parent(owner="jon.eberly@sevencorners.com"):
    return {"id": 94050, "project": "Axis Code", "relations": [],
            "fields": {"System.AssignedTo": {"uniqueName": owner},
                       "System.AreaPath": "Axis Code\\Team",
                       "System.IterationPath": "Axis Code\\2026\\Old"}}


@pytest.fixture
def board(monkeypatch):
    """Stores the created task from its patch document and reads it back."""
    seen = {"posts": [], "task": None, "sprint": "Axis Code\\2026\\Now"}

    def request(url, tok, method="GET", body=None, **kwargs):
        assert method == "POST"
        seen["posts"].append((url, body))
        fields = {op["path"][len("/fields/"):]: op["value"] for op in body
                  if op["path"].startswith("/fields/")}
        fields["System.AssignedTo"] = {"uniqueName": fields["System.AssignedTo"]}
        seen["task"] = {"id": 96200, "fields": fields, "relations": [
            op["value"] for op in body if op["path"] == "/relations/-"]}
        return {"id": 96200}

    def read_item(item, check_owner=True):
        assert item == 96200 and check_owner is False
        landed = copy.deepcopy(seen["task"])
        seen.get("spoil", lambda task: None)(landed)
        return landed

    monkeypatch.setattr(ado_read, "token", lambda: "t")
    monkeypatch.setattr(ado_read, "request", request)
    monkeypatch.setattr(ado_read, "read_item", read_item)
    monkeypatch.setattr(ado_write, "PROJECT_TEAM", {"Axis Code": "Team"})
    monkeypatch.setattr(ado_write, "current_iteration", lambda project: seen["sprint"])
    return seen


def make(up=None):
    return ado_write.create_child_task(up or parent(), "Reply to requester",
                                       "<div>They asked for a date.</div>", READER)


def test_the_task_is_created_once_with_its_parent_area_and_current_sprint(board):
    made = make()
    assert len(board["posts"]) == 1 and "/workitems/$Task?" in board["posts"][0][0]
    assert made["fields"]["System.AreaPath"] == "Axis Code\\Team"
    assert made["fields"]["System.IterationPath"] == "Axis Code\\2026\\Now"
    assert made["relations"][0]["rel"] == UP
    assert made["relations"][0]["url"].endswith("/94050")


def test_between_sprints_the_task_takes_the_parents_sprint(board):
    board["sprint"] = None
    assert make()["fields"]["System.IterationPath"] == "Axis Code\\2026\\Old"


def test_a_parent_someone_else_owns_is_refused(board):
    with pytest.raises(SystemExit):
        make(parent("someone@else.com"))
    assert board["posts"] == []


@pytest.mark.parametrize("spoil, said", [
    (lambda t: t["fields"].update({"System.AssignedTo": None}), "assigned to nobody"),
    (lambda t: t["relations"].clear(), "not under #94050"),
    (lambda t: t["fields"].update({"System.Description": "<div>They</div>"}), "truncated"),
])
def test_a_task_that_did_not_land_whole_is_named(board, spoil, said):
    board["spoil"] = spoil
    with pytest.raises(SystemExit) as stopped:
        make()
    assert "#96200" in str(stopped.value) and said in str(stopped.value)


def test_children_reads_only_the_child_links(monkeypatch):
    asked = []

    def request(url, tok, **kwargs):
        asked.append(url)
        return {"value": [{"id": 7, "fields": {"System.WorkItemType": "Task",
                                               "System.Title": "T", "System.State": "New"}}]}

    monkeypatch.setattr(ado_read, "token", lambda: "t")
    monkeypatch.setattr(ado_read, "request", request)
    raw = {"relations": [{"rel": DOWN, "url": "https://x/workItems/7"},
                         {"rel": UP, "url": "https://x/workItems/9"}]}
    assert ado_read.children(raw) == [{"id": 7, "type": "Task", "title": "T", "state": "New"}]
    assert "ids=7&" in asked[0]
    assert ado_read.children({"relations": []}) == [] and len(asked) == 1
