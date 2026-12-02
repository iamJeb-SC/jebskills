"""Tests for policy.py.

Nothing here touches the network, invokes az, or writes the real cache. The parsing and
filtering functions are fed the row shapes measured out of the live API on 2026-09-02,
the two az callers are monkeypatched, and the cache always lives under tmp_path.
"""

import json
from datetime import datetime, timedelta

import pytest

import policy

POWERBI_REMOTE = "https://sevencorners.visualstudio.com/Business%20Intelligence/_git/Power%20BI"
PLATFORM_REMOTE = ("https://sevencorners.visualstudio.com/DefaultCollection/"
                   "Axis%20Code/_git/Cornerstone-Platform")
CORNERSTONE_REMOTE = ("https://sevencorners.visualstudio.com/DefaultCollection/"
                      "Axis%20Code/_git/Cornerstone")

CORNERSTONE_ID = "ef7aac80-7756-44ae-8350-f70a669e3409"
PLATFORM_ID = "67eb6160-447f-4864-b68b-3ab3bce5141e"
POWERBI_ID = "9405591a-af06-44e4-9f47-f8fb2bc80f3b"
UNRELATED_ID = "01e7653b-d9f3-420d-ba67-f8ceb5dc76bc"


def row(rid, repo, ref, kind, enabled=True, blocking=True, settings=None, match="Exact",
        deleted=False):
    """One policy configuration in the shape the API actually returns."""
    scope = {"repositoryId": repo}
    if ref is not None:
        scope["refName"] = ref
        scope["matchKind"] = match
    body = dict(settings or {})
    body["scope"] = [scope]
    return {
        "id": rid,
        "isEnabled": enabled,
        "isBlocking": blocking,
        "isDeleted": deleted,
        "type": {"displayName": kind},
        "settings": body,
    }


# The Axis Code rows that matter, copied from the live read. Cornerstone has four enabled
# blocking policies on master and a disabled build policy on main; Cornerstone-Platform
# has none; the last row is the repository-wide file size restriction that carries no
# refName at all, on an unrelated repository.
AXIS_ROWS = [
    row(4722, CORNERSTONE_ID, "refs/heads/main", "Build", enabled=False,
        settings={"buildDefinitionId": 682, "queueOnSourceUpdateOnly": False}),
    row(4747, CORNERSTONE_ID, "refs/heads/master", "Minimum number of reviewers",
        settings={"minimumApproverCount": 1, "creatorVoteCounts": False,
                  "resetOnSourcePush": True}),
    row(4748, CORNERSTONE_ID, "refs/heads/master", "Work item linking"),
    row(4749, CORNERSTONE_ID, "refs/heads/master", "Require a merge strategy",
        settings={"allowSquash": True}),
    row(4750, CORNERSTONE_ID, "refs/heads/master", "Build",
        settings={"buildDefinitionId": 682, "queueOnSourceUpdateOnly": False}),
    row(1347, UNRELATED_ID, None, "File size restriction",
        settings={"maximumGitBlobSizeInBytes": 26214400}),
]

# Business Intelligence holds exactly one policy configuration and it is scoped to a
# repository that is not Power BI.
BI_ROWS = [
    row(2288, "858a8226-1bfb-4c91-90f4-4b70ba6a17f9", None, "File size restriction",
        settings={"maximumGitBlobSizeInBytes": 26214400}),
]


@pytest.fixture(autouse=True)
def cache_in_tmp(tmp_path, monkeypatch):
    """No test may write the real cache under the state directory."""
    monkeypatch.setattr(policy, "CACHE_PATH", tmp_path / "policy-cache.json")
    return tmp_path / "policy-cache.json"


@pytest.fixture
def no_az(monkeypatch):
    """Fail loudly if anything reaches az during a test that must not."""
    def boom(*args, **kwargs):
        raise AssertionError("an az call was made when it should not have been")
    monkeypatch.setattr(policy, "repo_id", boom)
    monkeypatch.setattr(policy, "blocking_policies", boom)
    monkeypatch.setattr(policy, "_run_argv", boom)
    monkeypatch.setattr(policy.subprocess, "run", boom)


REMOTE_BY_FOLDER = {
    "cornerstone": CORNERSTONE_REMOTE,
    "cornerstone-platform": PLATFORM_REMOTE,
    "powerbi": POWERBI_REMOTE,
}


def identity(repo_path, remote=None, branch="master"):
    """The identity dict repo_identity would return for a working tree.

    The remote defaults to the one whose repository name matches the folder, so a lookup
    for C:\\Git\\Cornerstone describes the Cornerstone repository. It used to default to
    the Cornerstone-Platform remote whatever the path was, which meant most cache tests
    were quietly asking for one repository with entries recorded for another, and they
    only passed because _find_entry matched on the path and ignored the names.
    """
    if remote is None:
        folder = str(repo_path).replace("/", "\\").rstrip("\\").rsplit("\\", 1)[-1]
        remote = REMOTE_BY_FOLDER[folder.lower()]
    parsed = policy.parse_remote(remote)
    parsed["repo_path"] = str(repo_path)
    parsed["default_branch"] = branch
    return parsed


def entry(repo_path, project, repo, branches, measured):
    return {"repo_path": str(repo_path), "project": project, "repo": repo,
            "branches": branches, "measured": measured}


def write_cache(path, guid, repo_path, project, repo, branches, measured):
    path.write_text(json.dumps({guid: entry(repo_path, project, repo, branches, measured)}),
                    encoding="utf-8")


def days_ago(days):
    return (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")


def offline(*args, **kwargs):
    raise policy.PolicyUnknown("az repos show: AADSTS700082 refresh token has expired")


# --- parse_remote: both remote shapes ---

def test_parse_remote_without_a_collection_segment():
    parsed = policy.parse_remote(POWERBI_REMOTE)
    assert parsed["org"] == "https://sevencorners.visualstudio.com/"
    assert parsed["collection"] is None
    assert parsed["project"] == "Business Intelligence"
    assert parsed["repo"] == "Power BI"


def test_parse_remote_with_a_collection_segment():
    parsed = policy.parse_remote(PLATFORM_REMOTE)
    assert parsed["org"] == "https://sevencorners.visualstudio.com/"
    assert parsed["collection"] == "DefaultCollection"
    assert parsed["project"] == "Axis Code"
    assert parsed["repo"] == "Cornerstone-Platform"


def test_parse_remote_strips_a_trailing_git_suffix():
    assert policy.parse_remote(POWERBI_REMOTE + ".git")["repo"] == "Power BI"


def test_parse_remote_ignores_a_trailing_slash():
    assert policy.parse_remote(POWERBI_REMOTE + "/")["repo"] == "Power BI"


def test_parse_remote_handles_embedded_credentials_and_a_port():
    parsed = policy.parse_remote(
        "https://user:token@tfs.local:8080/DefaultCollection/Proj/_git/Repo")
    assert parsed["org"] == "https://tfs.local:8080/"
    assert parsed["project"] == "Proj"
    assert parsed["repo"] == "Repo"


def test_parse_remote_rejects_a_url_with_no_git_segment():
    with pytest.raises(ValueError):
        policy.parse_remote("https://sevencorners.visualstudio.com/Axis%20Code/_apis/git")


def test_parse_remote_rejects_something_that_is_not_a_url():
    with pytest.raises(ValueError):
        policy.parse_remote("git@sevencorners:Power BI")


def test_parse_remote_rejects_an_empty_repository_name():
    with pytest.raises(ValueError):
        policy.parse_remote("https://sevencorners.visualstudio.com/Proj/_git/%20")


# --- blocking_branches: the client-side filter ---

def test_four_master_policies_collapse_to_one_branch_name():
    assert policy.blocking_branches(AXIS_ROWS, CORNERSTONE_ID) == ["master"]


def test_disabled_policy_on_main_is_excluded():
    assert "main" not in policy.blocking_branches(AXIS_ROWS, CORNERSTONE_ID)


def test_an_enabled_main_policy_would_have_counted():
    rows = list(AXIS_ROWS)
    rows[0] = row(4722, CORNERSTONE_ID, "refs/heads/main", "Build", enabled=True,
                  settings={"buildDefinitionId": 682})
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == ["main", "master"]


def test_a_non_blocking_policy_is_excluded():
    rows = [row(1, CORNERSTONE_ID, "refs/heads/master", "Comment requirements",
                blocking=False)]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == []


def test_a_deleted_policy_is_excluded():
    rows = [row(1, CORNERSTONE_ID, "refs/heads/master", "Build", deleted=True)]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == []


def test_repo_with_no_matching_rows_returns_an_empty_list():
    assert policy.blocking_branches(AXIS_ROWS, PLATFORM_ID) == []


def test_power_bi_has_no_policies_in_its_project():
    assert policy.blocking_branches(BI_ROWS, POWERBI_ID) == []


def test_a_repository_wide_scope_with_no_ref_name_is_not_a_branch():
    assert policy.blocking_branches(AXIS_ROWS, UNRELATED_ID) == []


def test_guid_match_is_case_insensitive():
    assert policy.blocking_branches(AXIS_ROWS, CORNERSTONE_ID.upper()) == ["master"]


def test_a_tag_scope_is_not_reported_as_a_branch():
    rows = [row(1, CORNERSTONE_ID, "refs/tags/v1", "Build")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == []


def test_a_nested_branch_keeps_its_full_short_name():
    rows = [row(1, CORNERSTONE_ID, "refs/heads/release/2026-09", "Build")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == ["release/2026-09"]


def test_a_padded_ref_name_still_matches():
    rows = [row(1, CORNERSTONE_ID, " refs/heads/master ", "Build")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == ["master"]


def test_a_trailing_slash_is_not_kept_in_the_branch_name():
    rows = [row(1, CORNERSTONE_ID, "refs/heads/master/", "Build")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == ["master"]


def test_filtering_without_a_guid_is_refused():
    with pytest.raises(ValueError):
        policy.blocking_branches(AXIS_ROWS, "")


def test_empty_rows_are_an_empty_list_not_an_error():
    assert policy.blocking_branches([], CORNERSTONE_ID) == []


# --- blocking_prefixes: the scopes that cannot be written as branch names ---

def test_live_rows_hold_no_prefix_scope_for_any_of_the_three_repos():
    for guid in (CORNERSTONE_ID, PLATFORM_ID):
        assert policy.blocking_prefixes(AXIS_ROWS, guid) == []
    assert policy.blocking_prefixes(BI_ROWS, POWERBI_ID) == []


def test_a_scope_with_no_ref_name_covers_every_branch():
    assert policy.blocking_prefixes(AXIS_ROWS, UNRELATED_ID) == [policy.EVERY_BRANCH]


def test_a_prefix_scope_on_all_heads_is_not_reported_as_a_branch():
    rows = [row(1, CORNERSTONE_ID, "refs/heads/", "Build", match="Prefix")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == []
    assert policy.blocking_prefixes(rows, CORNERSTONE_ID) == ["refs/heads/"]


def test_a_prefix_scope_on_a_folder_is_not_reported_as_a_branch():
    rows = [row(1, CORNERSTONE_ID, "refs/heads/releases/", "Minimum number of reviewers",
                match="Prefix")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == []
    assert policy.blocking_prefixes(rows, CORNERSTONE_ID) == ["refs/heads/releases/"]


def test_a_disabled_prefix_scope_does_not_count():
    rows = [row(1, CORNERSTONE_ID, "refs/heads/releases/", "Build", match="Prefix",
                enabled=False)]
    assert policy.blocking_prefixes(rows, CORNERSTONE_ID) == []


def test_a_prefix_scope_makes_the_repository_state_unknown(cache_in_tmp, monkeypatch):
    rows = [row(1, CORNERSTONE_ID, "refs/heads/releases/", "Build", match="Prefix")]
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: rows)

    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.protected_branches(r"C:\Git\Cornerstone")
    assert "refs/heads/releases/" in str(caught.value)
    assert not cache_in_tmp.exists()


def test_a_branch_under_a_prefix_scope_reads_as_protected(cache_in_tmp, monkeypatch):
    rows = [row(1, CORNERSTONE_ID, "refs/heads/releases/", "Build", match="Prefix")]
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: rows)
    assert policy.is_protected(r"C:\Git\Cornerstone", "releases/2026-09") is True


# --- repo_identity: git only, no az ---

def test_repo_identity_reads_the_remote_and_default_branch(monkeypatch):
    calls = []

    def fake(argv, timeout, what):
        calls.append(argv)
        if "remote" in argv:
            return PLATFORM_REMOTE + "\n"
        return "origin/master\n"

    monkeypatch.setattr(policy, "_run_argv", fake)
    got = policy.repo_identity(r"C:\Git\Cornerstone-Platform")
    assert got["project"] == "Axis Code"
    assert got["repo"] == "Cornerstone-Platform"
    assert got["default_branch"] == "master"
    assert got["repo_path"] == r"C:\Git\Cornerstone-Platform"
    assert all(argv[0] == "git" for argv in calls)


def test_repo_identity_tolerates_an_unset_remote_head(monkeypatch):
    def fake(argv, timeout, what):
        if "remote" in argv:
            return POWERBI_REMOTE + "\n"
        raise policy.PolicyUnknown(
            "git symbolic-ref: ref refs/remotes/origin/HEAD is not a symbolic ref")

    monkeypatch.setattr(policy, "_run_argv", fake)
    got = policy.repo_identity(r"C:\Git\PowerBI")
    assert got["default_branch"] is None
    assert got["project"] == "Business Intelligence"


def test_repo_identity_raises_when_there_is_no_origin(monkeypatch):
    def fake(argv, timeout, what):
        raise policy.PolicyUnknown(
            "git remote get-url origin: error: No such remote 'origin'")

    monkeypatch.setattr(policy, "_run_argv", fake)
    with pytest.raises(policy.PolicyUnknown):
        policy.repo_identity(r"C:\Git\Nowhere")


def test_repo_identity_raises_on_an_unparseable_remote(monkeypatch):
    monkeypatch.setattr(policy, "_run_argv", lambda argv, timeout, what: "not-a-url\n")
    with pytest.raises(policy.PolicyUnknown):
        policy.repo_identity(r"C:\Git\PowerBI")


# --- protected_branches: cache behaviour ---

def test_a_fresh_cache_hit_makes_no_az_calls(cache_in_tmp, monkeypatch, no_az):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", ["master"], days_ago(2))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "cache"


def test_a_cached_empty_list_is_a_hit_not_a_miss(cache_in_tmp, monkeypatch, no_az):
    write_cache(cache_in_tmp, PLATFORM_ID, r"C:\Git\Cornerstone-Platform", "Axis Code",
                "Cornerstone-Platform", [], days_ago(1))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone-Platform"))
    assert policy.protected_branches(r"C:\Git\Cornerstone-Platform") == []
    assert policy.LAST_READ["source"] == "cache"


def test_an_expired_entry_is_still_returned_when_az_fails(cache_in_tmp, monkeypatch, capsys):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", ["master"], days_ago(policy.CACHE_TTL_DAYS + 10))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)

    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "cache-stale"
    assert policy.LAST_READ["age_days"] > policy.CACHE_TTL_DAYS
    assert "cached answer" in capsys.readouterr().err


def test_an_expired_entry_is_replaced_when_az_answers(cache_in_tmp, monkeypatch):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", [], days_ago(policy.CACHE_TTL_DAYS + 1))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)

    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "network"
    assert policy.LAST_READ["rows"] == len(AXIS_ROWS)
    stored = json.loads(cache_in_tmp.read_text(encoding="utf-8"))
    assert stored[CORNERSTONE_ID]["branches"] == ["master"]


def test_an_az_failure_with_no_cache_raises_policy_unknown(cache_in_tmp, monkeypatch):
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)

    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.protected_branches(r"C:\Git\Cornerstone")
    assert "AADSTS700082" in str(caught.value)
    assert not cache_in_tmp.exists()


def test_a_cache_miss_measures_and_writes_the_entry(cache_in_tmp, monkeypatch):
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone-Platform"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: PLATFORM_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)

    assert policy.protected_branches(r"C:\Git\Cornerstone-Platform") == []
    stored = json.loads(cache_in_tmp.read_text(encoding="utf-8"))
    assert list(stored) == [PLATFORM_ID]
    assert stored[PLATFORM_ID]["project"] == "Axis Code"
    assert stored[PLATFORM_ID]["repo_path"] == r"C:\Git\Cornerstone-Platform"
    assert stored[PLATFORM_ID]["branches"] == []


def test_refresh_goes_to_the_network_over_a_fresh_entry(cache_in_tmp, monkeypatch):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", [], days_ago(1))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)

    assert policy.protected_branches(r"C:\Git\Cornerstone", refresh=True) == ["master"]
    assert policy.LAST_READ["source"] == "network"


def test_a_repository_recreated_under_a_new_guid_drops_the_old_key(cache_in_tmp, monkeypatch):
    write_cache(cache_in_tmp, "00000000-0000-0000-0000-000000000000", r"C:\Git\Cornerstone",
                "Axis Code", "Cornerstone", [], days_ago(1))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)

    policy.protected_branches(r"C:\Git\Cornerstone", refresh=True)
    stored = json.loads(cache_in_tmp.read_text(encoding="utf-8"))
    assert list(stored) == [CORNERSTONE_ID]


def test_an_unreadable_timestamp_counts_as_expired(cache_in_tmp, monkeypatch):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", ["master"], "not a timestamp")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)

    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "network"


def test_a_future_timestamp_counts_as_expired(cache_in_tmp, monkeypatch):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", [], days_ago(-400))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)

    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "network"


def test_an_entry_with_no_branch_list_is_not_a_hit(cache_in_tmp, monkeypatch):
    """The failure this module exists to prevent, reached through the cache.

    A dict entry with no branches key used to answer [] with source "cache", which a
    caller reads as permission to push. It has to be a miss instead.
    """
    cache_in_tmp.write_text(json.dumps({CORNERSTONE_ID: {
        "repo_path": r"C:\Git\Cornerstone", "project": "Axis Code",
        "repo": "Cornerstone", "measured": days_ago(2)}}), encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)

    with pytest.raises(policy.PolicyUnknown):
        policy.protected_branches(r"C:\Git\Cornerstone")


def test_an_entry_whose_branches_are_not_a_list_is_not_a_hit(cache_in_tmp, monkeypatch):
    cache_in_tmp.write_text(json.dumps({CORNERSTONE_ID: {
        "repo_path": r"C:\Git\Cornerstone", "project": "Axis Code",
        "repo": "Cornerstone", "branches": "master", "measured": days_ago(2)}}),
        encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)

    with pytest.raises(policy.PolicyUnknown):
        policy.protected_branches(r"C:\Git\Cornerstone")


def test_an_entry_that_is_not_a_dict_is_not_a_hit(cache_in_tmp, monkeypatch):
    cache_in_tmp.write_text(json.dumps({CORNERSTONE_ID: "master"}), encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)

    with pytest.raises(policy.PolicyUnknown):
        policy.protected_branches(r"C:\Git\Cornerstone")


def test_two_entries_for_one_path_do_not_resolve_by_file_order(cache_in_tmp, monkeypatch,
                                                               no_az, capsys):
    """A stale empty entry written first must not beat one that names master.

    Both are inside the TTL, so neither the age check nor the stale note fires, and the
    old behaviour returned whichever key came first in the file.
    """
    cache_in_tmp.write_text(json.dumps({
        "aaaaaaaa-0000-0000-0000-000000000000":
            entry(r"C:\Git\Cornerstone", "Axis Code", "Cornerstone", [], days_ago(1)),
        CORNERSTONE_ID:
            entry(r"C:\Git\Cornerstone", "Axis Code", "Cornerstone", ["master"],
                  days_ago(1)),
    }), encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))

    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "cache"
    assert "2 entries" in capsys.readouterr().err


def test_the_freshest_of_two_entries_for_one_path_wins(cache_in_tmp, monkeypatch, no_az):
    cache_in_tmp.write_text(json.dumps({
        CORNERSTONE_ID:
            entry(r"C:\Git\Cornerstone", "Axis Code", "Cornerstone", ["master"],
                  days_ago(20)),
        "bbbbbbbb-0000-0000-0000-000000000000":
            entry(r"C:\Git\Cornerstone", "Axis Code", "Cornerstone", ["develop"],
                  days_ago(1)),
    }), encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["develop"]


def test_a_corrupt_cache_file_is_a_miss_not_a_crash(cache_in_tmp, monkeypatch):
    cache_in_tmp.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)

    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]


def test_a_cache_whose_top_level_is_a_list_is_a_miss(cache_in_tmp, monkeypatch):
    cache_in_tmp.write_text("[1, 2, 3]", encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)

    with pytest.raises(policy.PolicyUnknown):
        policy.protected_branches(r"C:\Git\Cornerstone")


def test_an_entry_is_found_by_project_and_repo_when_the_path_moved(cache_in_tmp, monkeypatch,
                                                                  no_az):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"D:\old\Cornerstone", "Axis Code",
                "Cornerstone-Platform", ["master"], days_ago(1))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone-Platform"))
    assert policy.protected_branches(r"C:\Git\Cornerstone-Platform") == ["master"]
    assert policy.LAST_READ["source"] == "cache"


# --- is_protected: the unknown case is treated as protected ---

def test_is_protected_is_true_for_a_policied_branch(cache_in_tmp, monkeypatch, no_az):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", ["master"], days_ago(1))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    assert policy.is_protected(r"C:\Git\Cornerstone", "master") is True
    assert policy.is_protected(r"C:\Git\Cornerstone", "feature/x") is False


def test_is_protected_is_true_when_the_state_is_unknown(cache_in_tmp, monkeypatch):
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)
    assert policy.is_protected(r"C:\Git\Cornerstone", "feature/x") is True


# --- subprocess wrappers turn a failure into PolicyUnknown, never an empty list ---

def test_run_argv_turns_a_non_zero_exit_into_policy_unknown(monkeypatch):
    class Done:
        returncode = 1
        stdout = ""
        stderr = "ERROR: Please run 'az login' to setup account."

    monkeypatch.setattr(policy.subprocess, "run", lambda *a, **k: Done())
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy._run_argv(["az", "repos", "show"], 5, "az repos show")
    assert "az login" in str(caught.value)


def test_run_argv_turns_a_timeout_into_policy_unknown(monkeypatch):
    def timeout(*args, **kwargs):
        raise policy.subprocess.TimeoutExpired(cmd="az", timeout=5)

    monkeypatch.setattr(policy.subprocess, "run", timeout)
    with pytest.raises(policy.PolicyUnknown):
        policy._run_argv(["az", "repos", "show"], 5, "az repos show")


def test_run_argv_turns_a_missing_program_into_policy_unknown(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError(2, "The system cannot find the file specified")

    monkeypatch.setattr(policy.subprocess, "run", missing)
    with pytest.raises(policy.PolicyUnknown):
        policy._run_argv(["az", "repos", "show"], 5, "az repos show")


def az_returning(*pages, seen=None):
    """A fake _run_argv that answers each policy page in turn.

    Each page is a (rows, continuation token) pair, and the token comes back on stderr in
    the exact line az writes it on, logger name included, because that is what the module
    matches against.
    """
    calls = list(pages)

    def fake(argv, timeout, what, want_stderr=False):
        if seen is not None:
            seen.setdefault("argv", []).append(argv)
        rows, token = calls.pop(0)
        out = json.dumps({"count": len(rows), "value": rows})
        err = "DEBUG: cli.azure.cli.core.util:     'Content-Type': 'application/json'\n"
        if token:
            err += ("INFO: cli.azure.cli.core.util:     'x-ms-continuationtoken': '%s'\n"
                    % token)
        return (out, err) if want_stderr else out

    return fake


def test_blocking_policies_reads_every_row_with_no_shell(monkeypatch):
    seen = {}
    monkeypatch.setattr(policy, "_run_argv", az_returning((AXIS_ROWS, None), seen=seen))
    rows = policy.blocking_policies(policy.ORG, "Axis Code")
    assert rows == AXIS_ROWS
    argv = seen["argv"][0]
    assert argv[1:5] == ["rest", "--method", "get", "--url"]
    assert argv[5] == ("https://sevencorners.visualstudio.com/Axis Code"
                       "/_apis/policy/configurations")
    assert "$top=3000" in argv
    assert "api-version=7.1" in argv
    assert policy.ADO_RESOURCE in argv
    # No argument may carry an ampersand, which is the whole reason the query string is
    # passed through --uri-parameters rather than built into the url.
    assert not any("&" in str(part) for part in argv)


def test_the_module_no_longer_runs_anything_through_a_shell():
    assert not hasattr(policy, "_run_shell")


@pytest.mark.parametrize("project", ['A & B" `whoami` %PATH%', "%HOSTILE_VAR%",
                                     "Axis&Code", "Axis|Code", 'Axis"Code', "Axis>Code"])
def test_a_project_name_with_shell_metacharacters_is_refused(project, monkeypatch):
    """The project name used to be percent-encoded into the url instead of refused.

    Encoding was the only reason a percent sign had to survive as far as a command line
    that cmd.exe re-expands, and that is the character the %HOSTILE_VAR% injection needed.
    """
    def boom(*args, **kwargs):
        raise AssertionError("a process was started for a project that must be refused")

    monkeypatch.setattr(policy.subprocess, "run", boom)
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_policies(policy.ORG, project)


def test_blocking_policies_refuses_a_response_with_no_value_array(monkeypatch):
    monkeypatch.setattr(policy, "_run_argv",
                        lambda argv, timeout, what, want_stderr=False:
                        (json.dumps({"count": 0}), ""))
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_policies(policy.ORG, "Axis Code")


def test_blocking_policies_refuses_unparseable_output(monkeypatch):
    monkeypatch.setattr(policy, "_run_argv",
                        lambda argv, timeout, what, want_stderr=False:
                        ("<html>sign in</html>", ""))
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_policies(policy.ORG, "Axis Code")


def test_repo_id_reads_the_guid_out_of_az_repos_show(monkeypatch):
    seen = {}

    def fake(argv, timeout, what):
        seen["argv"] = argv
        return json.dumps({"id": POWERBI_ID, "name": "Power BI",
                           "defaultBranch": "refs/heads/master"})

    monkeypatch.setattr(policy, "_run_argv", fake)
    assert policy.repo_id(policy.ORG, "Business Intelligence", "Power BI") == POWERBI_ID
    assert "Business Intelligence" in seen["argv"]
    assert "Power BI" in seen["argv"]


def test_repo_id_refuses_a_response_with_no_id(monkeypatch):
    monkeypatch.setattr(policy, "_run_argv",
                        lambda argv, timeout, what: json.dumps({"name": "Power BI"}))
    with pytest.raises(policy.PolicyUnknown):
        policy.repo_id(policy.ORG, "Business Intelligence", "Power BI")


# --- main ---

def test_main_prints_what_it_measured(cache_in_tmp, monkeypatch, capsys):
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)

    assert policy.main(["--refresh", r"C:\Git\Cornerstone"]) == 0
    out = capsys.readouterr().out
    assert "protected      master" in out
    assert CORNERSTONE_ID in out
    assert "rows scanned   %d" % len(AXIS_ROWS) in out


def test_main_reports_an_unknown_state_with_a_non_zero_exit(cache_in_tmp, monkeypatch,
                                                            capsys):
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)

    assert policy.main([r"C:\Git\Cornerstone"]) == 2
    assert "treat every branch as protected" in capsys.readouterr().out


def test_main_show_prints_the_cache(cache_in_tmp, monkeypatch, capsys, no_az):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", ["master"], days_ago(3))
    assert policy.main(["--show"]) == 0
    out = capsys.readouterr().out
    assert CORNERSTONE_ID in out
    assert "protected: master" in out
    assert "3.0 days old" in out


def test_main_show_on_an_absent_cache_says_so(cache_in_tmp, capsys, no_az):
    assert policy.main(["--show"]) == 0
    assert "empty or unreadable" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Defects found by an adversarial pass against the live estate on 2026-09-02.
# Every one of these made the module report a protected branch as open, which is
# the single direction it must never fail in, so each keeps its own test.
# ---------------------------------------------------------------------------


def scoped_row(rid, scope, enabled=True, blocking=True, deleted=False, kind="Build"):
    """A policy row built from a raw scope dict, so a field can be left out entirely.

    The row() helper always writes matchKind alongside refName, which is exactly the
    field several of these defects are about, so it cannot express them.
    """
    body = {"id": rid, "isDeleted": deleted, "type": {"displayName": kind},
            "settings": {"scope": [scope]}}
    if enabled is not None:
        body["isEnabled"] = enabled
    if blocking is not None:
        body["isBlocking"] = blocking
    return body


def big_rows(count, repo=CORNERSTONE_ID, first=1):
    return [row(first + n, repo, "refs/heads/b%d" % (first + n), "Build")
            for n in range(count)]


# --- C1: a full page is a truncation signal, not an answer ---

def test_a_full_page_with_a_continuation_token_is_paged_through(monkeypatch):
    """$top is obeyed exactly and the body carries no continuation marker.

    Measured 2026-09-02: Axis Code holds 2515 configurations against a $top of 3000, so
    the old read had 485 rows of headroom and no way at all to notice when it ran out.
    """
    monkeypatch.setattr(policy, "POLICY_PAGE", 3)
    page1, page2 = big_rows(3, first=1), big_rows(2, first=10)
    monkeypatch.setattr(policy, "_run_argv",
                        az_returning((page1, "305"), (page2, None)))
    assert policy.blocking_policies(policy.ORG, "Axis Code") == page1 + page2


def test_the_continuation_token_is_sent_back_on_the_next_page(monkeypatch):
    seen = {}
    monkeypatch.setattr(policy, "POLICY_PAGE", 3)
    monkeypatch.setattr(policy, "_run_argv",
                        az_returning((big_rows(3), "305"), ([], None), seen=seen))
    policy.blocking_policies(policy.ORG, "Axis Code")
    assert "continuationToken=305" not in seen["argv"][0]
    assert "continuationToken=305" in seen["argv"][1]


def test_a_full_page_with_no_continuation_token_raises_rather_than_answering(monkeypatch):
    """The defect in its original form: a silently truncated read.

    Dropping Cornerstone's four rows off the end returns an empty protected list, and the
    gate then allows a push to master.
    """
    monkeypatch.setattr(policy, "POLICY_PAGE", 3)
    monkeypatch.setattr(policy, "_run_argv", az_returning((big_rows(3), None)))
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.blocking_policies(policy.ORG, "Axis Code")
    assert "truncated" in str(caught.value)


def test_a_repeating_continuation_token_raises(monkeypatch):
    monkeypatch.setattr(policy, "POLICY_PAGE", 2)
    monkeypatch.setattr(policy, "_run_argv",
                        az_returning((big_rows(2), "7"), (big_rows(2, first=5), "7")))
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.blocking_policies(policy.ORG, "Axis Code")
    assert "not advancing" in str(caught.value)


def test_paging_stops_at_the_page_ceiling(monkeypatch):
    monkeypatch.setattr(policy, "POLICY_PAGE", 1)
    monkeypatch.setattr(policy, "MAX_POLICY_PAGES", 3)
    pages = [(big_rows(1, first=n), str(100 + n)) for n in range(10)]
    monkeypatch.setattr(policy, "_run_argv", az_returning(*pages))
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.blocking_policies(policy.ORG, "Axis Code")
    assert "more than 3 pages" in str(caught.value)


def test_a_continuation_token_that_is_not_a_plain_id_is_refused(monkeypatch):
    monkeypatch.setattr(policy, "POLICY_PAGE", 1)
    monkeypatch.setattr(policy, "_run_argv",
                        az_returning((big_rows(1), "3 & whoami"), ([], None)))
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.blocking_policies(policy.ORG, "Axis Code")
    assert "not a plain id" in str(caught.value)


# --- C2: a non-Exact scope outside refs/heads/ was dropped by both functions ---

@pytest.mark.parametrize("ref", ["refs/", "refs/he", "REFS/", "refs/heads", "*"])
def test_a_prefix_scope_outside_refs_heads_is_still_a_prefix(ref):
    """A scope covering every branch in the repository read as no protection at all.

    The refs/heads/ test used to run before the matchKind test, so any of these came back
    with branches [] and prefixes [] together, and protected_branches answered with an
    empty list instead of raising.
    """
    rows = [row(1, CORNERSTONE_ID, ref, "Build", match="Prefix")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == []
    assert policy.blocking_prefixes(rows, CORNERSTONE_ID) == [ref.strip()]


@pytest.mark.parametrize("ref", ["refs/", "refs/he", "REFS/", "refs/heads", "*"])
def test_a_prefix_scope_outside_refs_heads_makes_the_state_unknown(ref, cache_in_tmp,
                                                                   monkeypatch):
    rows = [row(1, CORNERSTONE_ID, ref, "Build", match="Prefix")]
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: rows)
    assert policy.is_protected(r"C:\Git\Cornerstone", "master") is True
    with pytest.raises(policy.PolicyUnknown):
        policy.protected_branches(r"C:\Git\Cornerstone")


def test_an_exact_scope_outside_refs_heads_is_still_not_a_prefix():
    """A tag scope names one ref and protects no branch, so neither list may hold it."""
    rows = [row(1, CORNERSTONE_ID, "refs/tags/v1", "Build")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == []
    assert policy.blocking_prefixes(rows, CORNERSTONE_ID) == []


# --- C3: an absent matchKind is unknown, not Exact ---

MISSING_KIND_SCOPE = {"repositoryId": CORNERSTONE_ID, "refName": "refs/heads/releases/"}


def test_a_scope_with_no_match_kind_is_not_read_as_an_exact_branch():
    """1 of the 2515 live scopes omits matchKind, so this is live rather than theoretical.

    The old default answered branches ['releases'], which reads as "releases is protected
    and releases/2026-09 is not", and the gate then allowed a push to releases/2026-09.
    """
    rows = [scoped_row(1, MISSING_KIND_SCOPE)]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == []
    assert policy.blocking_prefixes(rows, CORNERSTONE_ID) == ["refs/heads/releases/"]


@pytest.mark.parametrize("kind", [None, ""])
def test_a_null_or_empty_match_kind_is_also_unknown(kind):
    scope = dict(MISSING_KIND_SCOPE, matchKind=kind)
    assert policy.blocking_branches([scoped_row(1, scope)], CORNERSTONE_ID) == []
    assert policy.blocking_prefixes([scoped_row(1, scope)], CORNERSTONE_ID) == [
        "refs/heads/releases/"]


def test_a_scope_with_no_match_kind_makes_the_state_unknown(cache_in_tmp, monkeypatch):
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies",
                        lambda *a: [scoped_row(1, MISSING_KIND_SCOPE)])
    assert policy.is_protected(r"C:\Git\Cornerstone", "releases/2026-09") is True


def test_an_explicit_exact_match_kind_still_names_a_branch():
    scope = dict(MISSING_KIND_SCOPE, matchKind="Exact", refName="refs/heads/master")
    assert policy.blocking_branches([scoped_row(1, scope)], CORNERSTONE_ID) == ["master"]


# --- C4: a cached branch list has to hold strings ---

@pytest.mark.parametrize("branches", [[123], [None], [["master"]], ["master", 123],
                                      [{"name": "master"}]])
def test_a_cached_branch_list_that_is_not_all_strings_is_not_a_hit(branches, cache_in_tmp,
                                                                   monkeypatch):
    """A cache hit is the normal path, because SKILL.md calls this with no refresh.

    [123] used to come back as [123]. run_record then coerces with str() and stores
    ["123"], so the gate's membership test against "master" failed and the push went
    through. ["master", 123] was worse: sorted() raised TypeError, which is not
    PolicyUnknown, so is_protected did not convert it and the exception escaped.
    """
    cache_in_tmp.write_text(json.dumps({CORNERSTONE_ID: {
        "repo_path": r"C:\Git\Cornerstone", "project": "Axis Code", "repo": "Cornerstone",
        "branches": branches, "measured": days_ago(2)}}), encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)

    with pytest.raises(policy.PolicyUnknown):
        policy.protected_branches(r"C:\Git\Cornerstone")
    assert policy.is_protected(r"C:\Git\Cornerstone", "master") is True


def test_a_malformed_cached_list_is_re_measured_when_az_answers(cache_in_tmp, monkeypatch):
    cache_in_tmp.write_text(json.dumps({CORNERSTONE_ID: {
        "repo_path": r"C:\Git\Cornerstone", "project": "Axis Code", "repo": "Cornerstone",
        "branches": [123], "measured": days_ago(2)}}), encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)
    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "network"


# --- C5: a path match alone is not an identity match ---

def test_an_entry_for_another_repository_at_the_same_path_is_not_served(cache_in_tmp,
                                                                        monkeypatch):
    """A reused working tree path served the wrong repository's answer.

    No az call is made on a cache hit, so the GUID key is never compared against the real
    repository either. The entry below records Cornerstone-Platform with nothing
    protected, under a fabricated GUID, at Cornerstone's path, and it used to be handed
    back for a Cornerstone lookup as an empty list. The measurement below is the real
    Cornerstone answer, so a cache hit would show as an empty list and a source of cache.
    """
    cache_in_tmp.write_text(json.dumps({"deadbeef-0000-0000-0000-000000000000": entry(
        r"C:\Git\Cornerstone", "Axis Code", "Cornerstone-Platform", [], days_ago(1))}),
        encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)
    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "network"


def test_an_entry_for_another_project_at_the_same_path_is_not_served(cache_in_tmp,
                                                                     monkeypatch):
    cache_in_tmp.write_text(json.dumps({CORNERSTONE_ID: entry(
        r"C:\Git\Cornerstone", "Business Intelligence", "Cornerstone", [], days_ago(1))}),
        encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: AXIS_ROWS)
    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "network"


def test_a_wrong_identity_entry_is_not_an_offline_fallback_either(cache_in_tmp,
                                                                  monkeypatch):
    cache_in_tmp.write_text(json.dumps({"deadbeef-0000-0000-0000-000000000000": entry(
        r"C:\Git\Cornerstone", "Axis Code", "Cornerstone-Platform", ["master"],
        days_ago(1))}), encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.protected_branches(r"C:\Git\Cornerstone")
    assert "AADSTS700082" in str(caught.value)


def test_the_matching_entry_at_that_path_is_still_served(cache_in_tmp, monkeypatch, no_az):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", ["master"], days_ago(1))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]


# --- C6: the offline fallback needs bounds ---

def test_a_stale_entry_with_no_timestamp_is_refused(cache_in_tmp, monkeypatch):
    cache_in_tmp.write_text(json.dumps({CORNERSTONE_ID: {
        "repo_path": r"C:\Git\Cornerstone", "project": "Axis Code", "repo": "Cornerstone",
        "branches": ["master"]}}), encoding="utf-8")
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.protected_branches(r"C:\Git\Cornerstone")
    assert "age cannot be judged" in str(caught.value)


def test_a_stale_entry_dated_in_the_future_is_refused(cache_in_tmp, monkeypatch):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", ["master"], days_ago(-9))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.protected_branches(r"C:\Git\Cornerstone")
    assert "in the future" in str(caught.value)


def test_a_stale_entry_past_the_age_ceiling_is_refused(cache_in_tmp, monkeypatch):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", ["master"], days_ago(400))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.protected_branches(r"C:\Git\Cornerstone")
    assert "day limit" in str(caught.value)


def test_an_empty_stale_answer_is_refused_however_young(cache_in_tmp, monkeypatch):
    """Cornerstone-Platform's master is genuinely unprotected today and cached as [].

    Add a policy to it, let the az token expire, and the unbounded fallback handed back
    the old empty answer and the run pushed to master.
    """
    write_cache(cache_in_tmp, PLATFORM_ID, r"C:\Git\Cornerstone-Platform", "Axis Code",
                "Cornerstone-Platform", [], days_ago(policy.CACHE_TTL_DAYS + 1))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone-Platform"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.protected_branches(r"C:\Git\Cornerstone-Platform")
    assert "worth nothing" in str(caught.value)
    assert policy.is_protected(r"C:\Git\Cornerstone-Platform", "master") is True


def test_a_stale_answer_naming_a_branch_inside_the_ceiling_is_still_served(cache_in_tmp,
                                                                           monkeypatch):
    write_cache(cache_in_tmp, CORNERSTONE_ID, r"C:\Git\Cornerstone", "Axis Code",
                "Cornerstone", ["master"], days_ago(policy.CACHE_STALE_MAX_DAYS - 1))
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", offline)
    monkeypatch.setattr(policy, "blocking_policies", offline)
    assert policy.protected_branches(r"C:\Git\Cornerstone") == ["master"]
    assert policy.LAST_READ["source"] == "cache-stale"


# --- C7: a braced GUID is the same GUID ---

def test_a_braced_repository_id_matches():
    rows = [row(1, "{%s}" % CORNERSTONE_ID, "refs/heads/master", "Build")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == ["master"]


def test_a_braced_and_upper_cased_repository_id_matches():
    rows = [row(1, "{%s}" % CORNERSTONE_ID.upper(), "refs/heads/master", "Build")]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == ["master"]


def test_a_braced_guid_on_the_lookup_side_matches_too():
    assert policy.blocking_branches(AXIS_ROWS, "{%s}" % CORNERSTONE_ID) == ["master"]


# --- C8: a missing isEnabled or isBlocking counts, it does not vanish ---

def test_a_row_with_no_is_enabled_still_counts():
    """Dropping the row is the unsafe direction, and isDeleted already defaults safely."""
    rows = [scoped_row(1, {"repositoryId": CORNERSTONE_ID, "refName": "refs/heads/master",
                           "matchKind": "Exact"}, enabled=None)]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == ["master"]


def test_a_row_with_no_is_blocking_still_counts():
    rows = [scoped_row(1, {"repositoryId": CORNERSTONE_ID, "refName": "refs/heads/master",
                           "matchKind": "Exact"}, blocking=None)]
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == ["master"]


def test_a_null_is_enabled_still_counts():
    rows = [scoped_row(1, {"repositoryId": CORNERSTONE_ID, "refName": "refs/heads/master",
                           "matchKind": "Exact"}, enabled=None, blocking=None)]
    rows[0]["isEnabled"] = None
    rows[0]["isBlocking"] = None
    assert policy.blocking_branches(rows, CORNERSTONE_ID) == ["master"]


def test_a_row_with_no_is_deleted_still_counts():
    body = {"id": 1, "isEnabled": True, "isBlocking": True,
            "type": {"displayName": "Build"},
            "settings": {"scope": [{"repositoryId": CORNERSTONE_ID,
                                    "refName": "refs/heads/master",
                                    "matchKind": "Exact"}]}}
    assert policy.blocking_branches([body], CORNERSTONE_ID) == ["master"]


def test_an_explicit_false_is_enabled_is_still_excluded():
    """The safe default must not have turned the disabled main policy back on."""
    assert policy.blocking_branches(AXIS_ROWS, CORNERSTONE_ID) == ["master"]


# --- C9: the remote url reached a shell command line ---

HOSTILE_REMOTE = ('https://x.com"&echo PWNED_BY_REMOTE_URL>injected.txt&"y.com'
                  '/Proj/_git/Repo')


HOSTILE_ORG = 'https://x.com"&echo PWNED_BY_REMOTE_URL>injected.txt&"y.com/'


def test_a_hostile_origin_url_does_not_parse_at_all():
    """Measured on 2026-09-02: this origin made the old shell form write injected.txt.

    The threat model is a working tree whose .git/config someone else wrote, which a
    fetched submodule or a hostile clone supplies. The host group used to be [^/]+, so
    the quote and the ampersand parsed as part of the hostname and rode into every az
    call from there.
    """
    with pytest.raises(ValueError):
        policy.parse_remote(HOSTILE_REMOTE)


@pytest.mark.parametrize("host", ['x.com"&whoami&"y.com', "x.com|whoami", "x.com>out",
                                  "x.com^y.com", "x com"])
def test_a_remote_host_that_is_not_a_plain_hostname_is_refused(host):
    with pytest.raises(ValueError):
        policy.parse_remote("https://%s/Proj/_git/Repo" % host)


def test_a_hostile_org_never_reaches_a_process_through_az_repos_show(monkeypatch,
                                                                    tmp_path):
    """The second half of the same defect, and the one the url check alone missed.

    az resolves to az.CMD and a .cmd runs through cmd.exe, so the no-shell argv form is
    re-parsed there. Measured on 2026-09-02 with Python 3.12.10: after the az rest url
    was already being refused, `az repos show --org <hostile org>` in argv form still
    wrote injected.txt.
    """
    def boom(*args, **kwargs):
        raise AssertionError("a process was started for an argument that must be refused")

    monkeypatch.setattr(policy.subprocess, "run", boom)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.repo_id(HOSTILE_ORG, "Proj", "Repo")
    assert "the command processor would act on" in str(caught.value)
    assert not (tmp_path / "injected.txt").exists()


def test_a_hostile_org_never_reaches_a_process_through_az_rest(monkeypatch, tmp_path):
    def boom(*args, **kwargs):
        raise AssertionError("a process was started for a url that must be refused")

    monkeypatch.setattr(policy.subprocess, "run", boom)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.blocking_policies(HOSTILE_ORG, "Proj")
    assert "not a plain Azure DevOps policy" in str(caught.value)
    assert not (tmp_path / "injected.txt").exists()


@pytest.mark.parametrize("bad", ["a&b", "a|b", "a>b", "a<b", "a^b", 'a"b', "a\nb"])
def test_an_az_argument_the_command_processor_would_act_on_is_refused(bad):
    with pytest.raises(policy.PolicyUnknown):
        policy._az_argv("az repos show", "repos", "show", "--project", bad)


def test_the_real_az_arguments_still_build():
    url = ("https://sevencorners.visualstudio.com/Axis Code"
           "/_apis/policy/configurations")
    argv = policy._az_argv("az rest policy configurations", "rest", "--url", url,
                           "--uri-parameters", "$top=3000")
    assert argv[1:] == ["rest", "--url", url, "--uri-parameters", "$top=3000"]
    policy._az_argv("az repos show", "repos", "show", "--project", "Business Intelligence",
                    "--repository", "Power BI")


@pytest.mark.parametrize("org", [
    'https://x.com"&whoami&"y.com/',
    "https://x.com`whoami`/",
    "https://x.com;rm -rf //",
    "https://x.com|whoami/",
    "https://x.com$(whoami)/",
    "file:///c:/windows/",
    "https://x.com/a%20b/",
])
def test_an_org_url_that_is_not_a_plain_host_is_refused(org):
    with pytest.raises(policy.PolicyUnknown):
        policy.configurations_url(org, "Axis Code")


def test_the_two_real_org_urls_still_build():
    """az takes the project segment unencoded and encodes it itself, measured 2515 rows."""
    assert policy.configurations_url(policy.ORG, "Axis Code") == (
        "https://sevencorners.visualstudio.com/Axis Code/_apis/policy/configurations")
    assert policy.configurations_url(policy.ORG, "Business Intelligence") == (
        "https://sevencorners.visualstudio.com/Business Intelligence"
        "/_apis/policy/configurations")
    assert policy.configurations_url("https://tfs.local:8080/", "Proj") == (
        "https://tfs.local:8080/Proj/_apis/policy/configurations")
    assert policy.configurations_url("https://dev.azure.com/sevencorners/", "Axis") == (
        "https://dev.azure.com/sevencorners/Axis/_apis/policy/configurations")


# --- C10: two crashes that were not PolicyUnknown and escaped the module ---

def test_a_scope_that_is_a_dict_rather_than_a_list_raises_policy_unknown():
    """It used to raise AttributeError, which is_protected does not catch."""
    bad = {"id": 1, "isEnabled": True, "isBlocking": True, "isDeleted": False,
           "type": {"displayName": "Build"},
           "settings": {"scope": {"repositoryId": CORNERSTONE_ID,
                                  "refName": "refs/heads/master"}}}
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_branches([bad], CORNERSTONE_ID)
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_prefixes([bad], CORNERSTONE_ID)


def test_settings_that_is_a_list_raises_policy_unknown():
    bad = {"id": 1, "isEnabled": True, "isBlocking": True, "isDeleted": False,
           "settings": [{"scope": []}]}
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_branches([bad], CORNERSTONE_ID)


def test_a_scope_entry_that_is_a_string_raises_policy_unknown():
    bad = {"id": 1, "isEnabled": True, "isBlocking": True, "isDeleted": False,
           "settings": {"scope": ["refs/heads/master"]}}
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_branches([bad], CORNERSTONE_ID)


def test_a_bare_list_response_body_raises_policy_unknown(monkeypatch):
    monkeypatch.setattr(policy, "_run_argv",
                        lambda argv, timeout, what, want_stderr=False: ("[1, 2, 3]", ""))
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.blocking_policies(policy.ORG, "Axis Code")
    assert "not an object" in str(caught.value)


def test_a_null_response_body_raises_policy_unknown(monkeypatch):
    monkeypatch.setattr(policy, "_run_argv",
                        lambda argv, timeout, what, want_stderr=False: ("null", ""))
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_policies(policy.ORG, "Axis Code")


def test_a_value_field_that_is_not_a_list_raises_policy_unknown(monkeypatch):
    monkeypatch.setattr(policy, "_run_argv",
                        lambda argv, timeout, what, want_stderr=False:
                        (json.dumps({"count": 1, "value": {"id": 1}}), ""))
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_policies(policy.ORG, "Axis Code")


def test_a_broken_row_reads_as_protected_rather_than_crashing(cache_in_tmp, monkeypatch):
    bad = {"id": 1, "isEnabled": True, "isBlocking": True, "isDeleted": False,
           "settings": {"scope": {"repositoryId": CORNERSTONE_ID}}}
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: [bad])
    assert policy.is_protected(r"C:\Git\Cornerstone", "master") is True


# --- C11: the shortened dev.azure.com remote ---

def test_the_shortened_dev_azure_remote_names_the_project_after_the_repository():
    """Azure DevOps emits this form when the repository name equals the project name."""
    parsed = policy.parse_remote("https://dev.azure.com/sevencorners/_git/Cornerstone")
    assert parsed["org"] == "https://dev.azure.com/sevencorners/"
    assert parsed["project"] == "Cornerstone"
    assert parsed["repo"] == "Cornerstone"
    assert parsed["collection"] is None


def test_the_full_dev_azure_remote_still_parses():
    parsed = policy.parse_remote(
        "https://dev.azure.com/sevencorners/Axis%20Code/_git/Cornerstone")
    assert parsed["org"] == "https://dev.azure.com/sevencorners/"
    assert parsed["project"] == "Axis Code"
    assert parsed["repo"] == "Cornerstone"


# ---------------------------------------------------------------------------
# Found by a second adversarial pass over the fixes above, on 2026-09-02.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ref", [12345, ["refs", "heads", "master"],
                                 {"path": "refs/heads/master"}, True])
def test_a_ref_name_that_is_not_text_raises_rather_than_vanishing(ref):
    """The branch disappeared from both lists with no error at all.

    str() of any of these is truthy, so the empty-ref branch in blocking_prefixes never
    fired, and it does not begin refs/heads/, so blocking_branches dropped it too. A
    protected branch left the answer silently, which is the exact contract this module
    exists to hold.
    """
    rows = [scoped_row(1, {"repositoryId": CORNERSTONE_ID, "refName": ref,
                           "matchKind": "Exact"})]
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_branches(rows, CORNERSTONE_ID)
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_prefixes(rows, CORNERSTONE_ID)


@pytest.mark.parametrize("kind", [1, ["Exact"], {"kind": "Exact"}, True])
def test_a_match_kind_that_is_not_text_raises(kind):
    rows = [scoped_row(1, {"repositoryId": CORNERSTONE_ID,
                           "refName": "refs/heads/master", "matchKind": kind})]
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_branches(rows, CORNERSTONE_ID)


def test_a_ref_name_that_is_not_text_reads_as_protected(cache_in_tmp, monkeypatch):
    rows = [scoped_row(1, {"repositoryId": CORNERSTONE_ID, "refName": 12345,
                           "matchKind": "Exact"})]
    monkeypatch.setattr(policy, "repo_identity",
                        lambda path: identity(r"C:\Git\Cornerstone"))
    monkeypatch.setattr(policy, "repo_id", lambda *a: CORNERSTONE_ID)
    monkeypatch.setattr(policy, "blocking_policies", lambda *a: rows)
    assert policy.is_protected(r"C:\Git\Cornerstone", "master") is True


def test_a_percent_variable_in_a_project_name_never_reaches_a_process(monkeypatch,
                                                                      tmp_path):
    """az.cmd forwards its arguments with a bare %*, so cmd expands %name% inside them.

    Measured on 2026-09-02 against the real installed az.cmd: a project of %HOSTILE_VAR%
    out of a hostile remote, with that variable holding an ampersand and a redirect,
    wrote a file. Percent signs were being allowed through on the reasoning that the url
    needed them, and the url no longer does.
    """
    def boom(*args, **kwargs):
        raise AssertionError("a process was started for an argument that must be refused")

    monkeypatch.setattr(policy.subprocess, "run", boom)
    monkeypatch.chdir(tmp_path)
    parsed = policy.parse_remote(
        "https://sevencorners.visualstudio.com/%25HOSTILE_VAR%25/_git/Power%20BI")
    assert parsed["project"] == "%HOSTILE_VAR%"
    with pytest.raises(policy.PolicyUnknown):
        policy.repo_id(policy.ORG, parsed["project"], parsed["repo"])
    with pytest.raises(policy.PolicyUnknown):
        policy.blocking_policies(policy.ORG, parsed["project"])
    assert not list(tmp_path.iterdir())


def test_a_continuation_token_planted_in_a_response_body_is_ignored(monkeypatch):
    """A bare search over stderr also read the response bodies --debug dumps there.

    Measured: a policy field holding the text 'x-ms-continuationtoken': '999999' was read
    as the token, and the loop then skipped every row between the real end of the page
    and id 999999 and returned a short list with no error.
    """
    monkeypatch.setattr(policy, "POLICY_PAGE", 2)

    def fake(argv, timeout, what, want_stderr=False):
        out = json.dumps({"count": 2, "value": big_rows(2)})
        err = ("DEBUG: cli.azure.cli.core.util: Response content:\n"
               "{\"description\": \"'x-ms-continuationtoken': '999999'\"}\n")
        return (out, err) if want_stderr else out

    monkeypatch.setattr(policy, "_run_argv", fake)
    with pytest.raises(policy.PolicyUnknown) as caught:
        policy.blocking_policies(policy.ORG, "Axis Code")
    assert "truncated" in str(caught.value)


def test_the_token_is_taken_from_the_header_line_even_with_a_planted_body(monkeypatch):
    monkeypatch.setattr(policy, "POLICY_PAGE", 2)
    pages = [(big_rows(2), None), ([], None)]

    def fake(argv, timeout, what, want_stderr=False):
        rows, _ = pages.pop(0)
        out = json.dumps({"count": len(rows), "value": rows})
        err = ("DEBUG: cli.azure.cli.core.util: Response content:\n"
               "{\"description\": \"'x-ms-continuationtoken': '999999'\"}\n"
               "INFO: cli.azure.cli.core.util:     'x-ms-continuationtoken': '3'\n")
        return (out, err) if want_stderr else out

    monkeypatch.setattr(policy, "_run_argv", fake)
    assert len(policy.blocking_policies(policy.ORG, "Axis Code")) == 2


@pytest.mark.parametrize("value", [0, "", [], {}, 0.0])
def test_a_falsy_but_present_is_enabled_still_counts(value):
    """Only the JSON literal false turns a row off.

    Special casing None alone still dropped a row whose isEnabled was 0 or an empty list,
    and dropping a row is the direction that reads as an open branch.
    """
    body = {"id": 1, "isEnabled": value, "isBlocking": value,
            "settings": {"scope": [{"repositoryId": CORNERSTONE_ID,
                                    "refName": "refs/heads/master",
                                    "matchKind": "Exact"}]}}
    assert policy.blocking_branches([body], CORNERSTONE_ID) == ["master"]


@pytest.mark.parametrize("value", [0, "", [], {}, None, "false"])
def test_a_falsy_but_present_is_deleted_does_not_delete_the_row(value):
    body = {"id": 1, "isEnabled": True, "isBlocking": True, "isDeleted": value,
            "settings": {"scope": [{"repositoryId": CORNERSTONE_ID,
                                    "refName": "refs/heads/master",
                                    "matchKind": "Exact"}]}}
    assert policy.blocking_branches([body], CORNERSTONE_ID) == ["master"]


def test_a_truthy_but_not_true_is_deleted_still_counts_the_row():
    body = {"id": 1, "isEnabled": True, "isBlocking": True, "isDeleted": "yes",
            "settings": {"scope": [{"repositoryId": CORNERSTONE_ID,
                                    "refName": "refs/heads/master",
                                    "matchKind": "Exact"}]}}
    assert policy.blocking_branches([body], CORNERSTONE_ID) == ["master"]
