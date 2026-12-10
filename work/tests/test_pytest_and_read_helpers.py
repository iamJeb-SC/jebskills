"""A pytest run over a tests folder and a site read helper are not production writes (issue 21).

Before this change the classifier read every script a command ran, and a test file whose
fixture text names prddb09 beside `EXEC dbo.usp_Fake_1` made `py -m pytest tests/test_x.py` a
production write, as did `py dwq.py --help`, whose read-only guard names the hosts and holds the
mutation words it refuses. The pytest tests whose names start with test_control pass before the
change too; the helper tests set READ_HELPERS, which did not exist before it.
"""

import subprocess
from pathlib import Path
from unittest import mock

import pytest

import action_class
import siteconfig

from .test_round_five import RoundFive

FIXTURE_TEXT = ("FIXTURE = '''\n-- prddb09.AxisCore\nEXEC dbo.usp_Fake_1\n'''\n"
                "def test_fixture():\n    assert 'prddb09' in FIXTURE\n")
DEPLOY = ("import pyodbc\nc = pyodbc.connect('Server=prddb09;Database=AxisCore')\n"
          "c.execute('DELETE FROM dbo.BOP_Appointment WHERE 1=1')\n")
GUARD = ("HOSTS = ('prddb09', 'sdproddw')\n"
         "REFUSED = ('insert', 'update', 'delete', 'drop', 'exec', 'sp_', 'usp_')\n"
         "def check_read_only(sql):\n    return sql.lstrip().lower().startswith('select')\n")


def fwd(path):
    return str(path).replace("\\", "/")


def classed(command, cwd):
    return action_class.classify_detail("Bash", {"command": command}, str(cwd), lookups=False)[0]


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
                   + [str(a) for a in args], cwd=str(cwd), check=True, capture_output=True)


@pytest.fixture
def suite(tmp_path):
    """A project with a tests folder holding fixture text, and a deploy script under tests."""
    tests = tmp_path / "proj" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_fixture.py").write_text(FIXTURE_TEXT, encoding="utf-8")
    (tests / "conftest.py").write_text(FIXTURE_TEXT, encoding="utf-8")
    (tests / "fixtures").mkdir()
    (tests / "fixtures" / "proc.sql").write_text("-- prddb09\nEXEC dbo.usp_Fake_1\n", encoding="utf-8")
    (tests / "do_thing.py").write_text(DEPLOY, encoding="utf-8")
    (tmp_path / "proj" / "deploy.py").write_text(DEPLOY, encoding="utf-8")
    views = tmp_path / "proj" / "views"
    views.mkdir()
    (views / "test_deploy.py").write_text(FIXTURE_TEXT, encoding="utf-8")
    return tmp_path / "proj"


def test_a_pytest_run_over_test_files_is_classed_by_its_own_words(suite):
    t = fwd(suite / "tests")
    for command in ("py -X utf8 -m pytest tests/test_fixture.py -q",
                    "python -m pytest %s/test_fixture.py -q -p no:cacheprovider" % t,
                    "py -X utf8 -m pytest tests/test_fixture.py -q -pno:cacheprovider",
                    'py -m pytest "%s/test_fixture.py" -k "fixture" --basetemp %s/bt' % (t, fwd(suite)),
                    "py -m pytest tests/conftest.py tests/test_fixture.py tests/fixtures/proc.sql",
                    "py -X utf8 -m pytest tests/test_fixture.py::test_fixture -q 2>&1 | tail -5",
                    "py -X utf8 -m pytest tests -q",
                    "pytest tests/test_fixture.py -q"):
        assert classed(command, suite) is None, command


def test_control_the_same_test_file_run_by_python_itself_is_read(suite):
    assert classed("py -X utf8 tests/test_fixture.py", suite) == "prod-write"


def test_control_a_write_script_under_tests_run_by_python_is_a_production_write(suite):
    for command in ("py tests/do_thing.py", "python %s" % fwd(suite / "tests" / "do_thing.py"),
                    "py -m pytest tests/test_fixture.py && py tests/do_thing.py"):
        assert classed(command, suite) == "prod-write", command


def test_a_pytest_run_that_loads_code_no_test_path_names_is_read_in_full(suite):
    for command in ("py -m pytest -p evil tests/test_fixture.py",
                    "py -m pytest -pevil tests/test_fixture.py",
                    "py -m pytest @args.txt tests/test_fixture.py",
                    "py -m pytest --pyargs tests/test_fixture.py",
                    "py -m pytest -c other.ini tests/test_fixture.py",
                    "py -m pytest --rootdir=. tests/test_fixture.py",
                    "py -m pytest --confcutdir . tests/test_fixture.py",
                    "py -m pytest -o addopts=-pevil tests/test_fixture.py",
                    "PYTEST_ADDOPTS=-pevil py -m pytest tests/test_fixture.py",
                    "PYTEST_PLUGINS=evil py -m pytest tests/test_fixture.py",
                    "export PYTEST_ADDOPTS=-pevil; py -m pytest tests/test_fixture.py"):
        assert classed(command, suite) == "prod-write", command


def test_a_file_outside_a_tests_folder_is_read_even_in_a_pytest_run(suite):
    for command in ("py -m pytest tests/test_fixture.py deploy.py",
                    "py -m pytest views/test_deploy.py",
                    "py -m pytest tests/../deploy.py"):
        assert classed(command, suite) == "prod-write", command


def test_a_test_file_the_command_copies_in_is_read_as_its_source(suite):
    command = "cp deploy.py tests/test_new.py && py -m pytest tests/test_new.py"
    assert classed(command, suite) == "prod-write"


def test_control_a_pytest_command_that_names_a_production_write_itself_is_one(suite):
    for command in ('py -m pytest tests/test_fixture.py --server prddb09 --sql "DELETE FROM dbo.T"',
                    'py -m pytest tests/test_fixture.py && sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"'):
        assert classed(command, suite) == "prod-write", command


def test_the_tests_folder_is_a_whole_folder_name():
    assert action_class.under_a_tests_folder(Path("C:/a/tests/test_x.py"))
    assert action_class.under_a_tests_folder(Path("C:/a/Tests/sub/fixture.sql"))
    assert not action_class.under_a_tests_folder(Path("C:/a/mytests/test_x.py"))
    assert not action_class.under_a_tests_folder(Path("C:/a/tests"))


@pytest.fixture
def helpers(tmp_path, monkeypatch):
    """A repository holding two read helpers, one loading the other from beside it, committed,
    with a worktree of it, and READ_HELPERS naming the two in the main checkout."""
    repo = tmp_path / "repo"
    (repo / "_Tooling" / "dwq").mkdir(parents=True)
    (repo / "_Tooling" / "prdq").mkdir(parents=True)
    (repo / "_Tooling" / "dwq" / "dwq.py").write_text(GUARD, encoding="utf-8")
    (repo / "_Tooling" / "prdq" / "prdq.py").write_text(
        GUARD + "import importlib.util\n# loads ../dwq/dwq.py\n", encoding="utf-8")
    git("init", "-q", "-b", "master", repo, cwd=tmp_path)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "helpers", cwd=repo)
    worktree = tmp_path / "wt"
    git("worktree", "add", "-q", "-b", "ab-1", worktree, cwd=repo)
    monkeypatch.setattr(action_class, "READ_HELPERS",
                        (fwd(repo / "_Tooling" / "dwq" / "dwq.py"),
                         fwd(repo / "_Tooling" / "prdq" / "prdq.py")))
    return repo, worktree


def dwq(root):
    return fwd(root / "_Tooling" / "dwq" / "dwq.py")


def prdq(root):
    return fwd(root / "_Tooling" / "prdq" / "prdq.py")


def test_a_listed_helper_is_a_read(helpers):
    repo, _ = helpers
    for command in ("py -X utf8 %s --help" % dwq(repo), "py -X utf8 %s --help" % prdq(repo),
                    'py -X utf8 %s --sql "SELECT 1"' % dwq(repo),
                    'py -X utf8 %s --sql "SELECT name FROM sys.objects WHERE name LIKE \'usp_%%\'"' % prdq(repo),
                    'py -X utf8 _Tooling/dwq/dwq.py --sql "SELECT 1" 2>&1 | tail -3'):
        assert classed(command, repo) is None, command


def test_an_unchanged_worktree_copy_is_a_read(helpers, tmp_path):
    _, worktree = helpers
    assert classed('py -X utf8 %s --sql "SELECT 1"' % prdq(worktree), tmp_path) is None
    assert classed("py -X utf8 %s --help" % dwq(worktree), tmp_path) is None


def test_an_edited_worktree_copy_is_read(helpers, tmp_path):
    _, worktree = helpers
    (worktree / "_Tooling" / "dwq" / "dwq.py").write_text(GUARD + "# edited\n", encoding="utf-8")
    assert classed("py %s --help" % dwq(worktree), tmp_path) == "prod-write"
    git("commit", "-q", "-am", "edited on the branch", cwd=worktree)
    assert classed("py %s --help" % dwq(worktree), tmp_path) == "prod-write"
    # prdq loads the dwq beside it, so an edited dwq takes prdq's pass in that checkout too.
    assert classed("py %s --help" % prdq(worktree), tmp_path) == "prod-write"


def test_an_edited_main_copy_is_read(helpers, tmp_path):
    repo, _ = helpers
    (repo / "_Tooling" / "dwq" / "dwq.py").write_text(GUARD + "# edited\n", encoding="utf-8")
    assert classed("py %s --help" % dwq(repo), tmp_path) == "prod-write"
    assert classed("py %s --help" % prdq(repo), tmp_path) == "prod-write"


def test_a_copy_outside_the_repository_is_read(helpers, tmp_path):
    loose = tmp_path / "loose" / "_Tooling" / "dwq"
    loose.mkdir(parents=True)
    (loose / "dwq.py").write_text(GUARD, encoding="utf-8")
    assert classed("py %s --help" % fwd(loose / "dwq.py"), tmp_path) == "prod-write"
    other = tmp_path / "other"
    (other / "_Tooling" / "dwq").mkdir(parents=True)
    (other / "_Tooling" / "dwq" / "dwq.py").write_text(GUARD, encoding="utf-8")
    git("init", "-q", "-b", "master", other, cwd=tmp_path)
    git("add", "-A", cwd=other)
    git("commit", "-q", "-m", "a copy", cwd=other)
    assert classed("py %s --help" % dwq(other), tmp_path) == "prod-write"


def test_control_with_no_helper_listed_the_helper_is_read(helpers, tmp_path, monkeypatch):
    repo, _ = helpers
    monkeypatch.setattr(action_class, "READ_HELPERS", ())
    assert classed("py %s --help" % dwq(repo), tmp_path) == "prod-write"
    monkeypatch.setattr(action_class, "READ_HELPERS", ("_Tooling/dwq/dwq.py",))
    assert classed("py %s --help" % dwq(repo), repo) == "prod-write"


def test_control_a_production_write_beside_a_helper_is_one(helpers, tmp_path):
    repo, _ = helpers
    for command in ('py %s --sql "SELECT 1" && sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"' % dwq(repo),
                    'py %s --sql "SELECT 1"; py %s' % (dwq(repo), fwd(tmp_path / "deploy.py")),
                    'py %s --server prddb09 --sql "DELETE FROM dbo.T"' % prdq(repo)):
        (tmp_path / "deploy.py").write_text(DEPLOY, encoding="utf-8")
        assert classed(command, tmp_path) == "prod-write", command


def test_the_site_key_is_a_list_of_text():
    siteconfig._check({"production": {"read_helpers": ["C:/r/_Tooling/dwq/dwq.py"]}}, "site")
    for wrong in ("C:/r/dwq.py", [""], [1], {"a": "b"}):
        with pytest.raises(siteconfig.SiteConfigError):
            siteconfig._check({"production": {"read_helpers": wrong}}, "site")


class TestTheLiveGate(RoundFive):
    """The hook, deciding for a run and for the desk, allows the two reads and still asks for a word
    when a test folder's script is run by python itself."""

    def test_a_pytest_run_over_fixture_text_passes_the_gate(self):
        self.put("tests/test_fixture.py", FIXTURE_TEXT)
        self.put("tests/do_thing.py", DEPLOY)
        self.assertAllowed("py -X utf8 -m pytest tests/test_fixture.py -q")
        self.assertAllowed("py -X utf8 -m pytest %s/tests -q" % self.S)
        (code, message), _ = self.both("py -X utf8 tests/do_thing.py")
        self.assertEqual(code, 2, message)
        self.assertIn("prod-write", message)
        # A copy over an existing test file is not read for its source by the classifier, and the
        # fence denies it for a run instead.
        self.put("deploy.py", DEPLOY)
        (code, message), _ = self.both("cp deploy.py tests/test_fixture.py && py -m pytest tests/test_fixture.py")
        self.assertEqual(code, 2, message)

    def test_a_listed_helper_passes_the_gate(self):
        repo = self.tmp / "repo"
        (repo / "_Tooling" / "dwq").mkdir(parents=True)
        (repo / "_Tooling" / "dwq" / "dwq.py").write_text(GUARD, encoding="utf-8")
        git("init", "-q", "-b", "master", repo, cwd=self.tmp)
        git("add", "-A", cwd=repo)
        git("commit", "-q", "-m", "helper", cwd=repo)
        command = 'py -X utf8 %s --sql "SELECT 1"' % dwq(repo)
        (code, message), _ = self.both(command)
        self.assertEqual(code, 2, message)
        with mock.patch.object(action_class, "READ_HELPERS", (dwq(repo),)):
            self.assertAllowed(command)
