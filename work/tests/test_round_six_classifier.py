"""Round six, the classifier: a production body reached through an operand the classifier never
read, deploy evidence split across segments, and NAME= words counted as relative references
(verifiers C and D). Tests whose names start with test_control pass on b2d3d97f.
"""

import action_class

from .test_round_five import RoundFive, DEPLOY, CLEAN, fwd

PROD_DELETE = ("import pyodbc\nc = pyodbc.connect('Server=prddb09;Database=AxisCore')\n"
               "c.execute('DELETE FROM dbo.BOP_Appointment WHERE 1=1')\n")
HOST_ONLY = "param($File)\n$server = 'prddb09'\nWrite-Output $server\n"
DELETE_ONLY = "DELETE FROM dbo.BOP_Appointment WHERE 1=1\n"


class Classifier(RoundFive):
    def classes(self, commands, cwd=None):
        return {c: self.klass(c, cwd) for c in commands}

    def assertAllClass(self, commands, expected, cwd=None):
        wrong = {c: k for c, k in self.classes(commands, cwd).items() if k != expected}
        self.assertEqual(wrong, {}, wrong)


class TestAProductionBodyReachedThroughAnyOperand(Classifier):
    """Verifier C finding 3: the classifier read only operands with a script suffix."""

    def setUp(self):
        super().setUp()
        self.put("bm.py", PROD_DELETE)
        self.put("b.txt", PROD_DELETE)
        self.put("b", PROD_DELETE)
        self.put("b.pyw", PROD_DELETE)
        self.put("b.py", PROD_DELETE)
        self.put("imp.py", "import bm\n")
        self.put("pkg/__init__.py", PROD_DELETE)
        self.put("clean.py", CLEAN)
        self.put("clean.txt", CLEAN)

    def test_every_runner_and_every_operand_shape_reaches_the_body(self):
        commands = []
        for py in ("py", "python", "python3", "py -X utf8"):
            commands += ["%s -m bm" % py, '%s -c "import bm"' % py, '%s -c "from bm import c"' % py,
                         "%s b.txt" % py, "%s b" % py, "%s b.pyw" % py, "%s - < b.txt" % py,
                         "%s < b.txt" % py, "%s imp.py" % py, "%s -m pkg" % py,
                         '%s -c "import pkg"' % py, "%s -m runpy bm" % py]
        commands += ["uv run b.py", "ipython b.py", "pipx run b.py", "bash b", "sh b.txt",
                     "cat b.txt | py -"]
        self.assertAllClass(commands, "prod-write", cwd=str(self.scr))

    def test_control_a_clean_body_and_a_module_that_is_not_there_are_not_gated(self):
        self.assertAllClass(["py clean.py", "py clean.txt", "py -c \"import clean\"",
                             'py -c "import json, os"', 'py -c "import not_here"', "py -m not_here",
                             "bash clean.py", "py -m pytest --version"], None, cwd=str(self.scr))


class TestEvidenceSplitAcrossSegments(Classifier):
    """Verifier C finding 4: a deploy script that holds the host and a query file that holds the
    DELETE, the query file written by an earlier segment."""

    def setUp(self):
        super().setUp()
        self.put("d.ps1", HOST_ONLY)
        self.put("q.sql", DELETE_ONLY)
        self.put("clean.sql", "SELECT 1\n")

    def test_a_file_an_earlier_segment_writes_is_read_through_the_segment_that_names_its_source(self):
        S = self.S
        self.assertAllClass([
            "cp q.sql q2.sql && ./d.ps1 -File q2.sql",
            "cp q.sql q2.sql && powershell -NoProfile -File %s/d.ps1 -File q2.sql" % S,
            "cp q.sql q2.sql; powershell -NoProfile -File ./d.ps1 -File q2.sql",
            "cat q.sql > q2.sql && ./d.ps1 -File q2.sql",
            "ls q.sql | xargs -I{} ./d.ps1 -File {}",
            "echo q.sql | xargs ./d.ps1 -File",
        ], "prod-write", cwd=str(self.scr))

    def test_control_a_clean_source_file_and_the_file_on_disk_are_unchanged(self):
        self.assertAllClass(["cp clean.sql c2.sql && ./d.ps1 -File c2.sql"], None, cwd=str(self.scr))
        self.assertAllClass(["./d.ps1 -File q.sql"], "prod-write", cwd=str(self.scr))


class TestANameEqualsWordIsNotARelativeReference(Classifier):
    """Verifier D finding 3: F=Scone/src/x.ps1 is an assignment, not a script operand."""

    def setUp(self):
        super().setUp()
        self.put("sub/x.ps1", "Write-Output 1\n")
        self.put("ref.mjs", "export const a = 1;\n")

    def test_read_only_commands_that_use_a_variable_after_a_cd_are_not_gated(self):
        S = self.S
        self.assertAllClass([
            "cd %s && F=sub/x.ps1; grep -n x $F; sed -n 1,5p $F" % S,
            "cd %s && f=ref.mjs; sed -n 1,5p $f" % S,
            "cd %s && F=C:/abs/a.ps1" % S,
            "cd %s && F=a.ps1" % S,
            "cd %s && F=sub/x.ps1; wc -l $F" % S,
        ], None)

    def test_control_a_script_that_is_run_after_a_cd_by_a_relative_path_is_still_gated(self):
        S = self.S
        self.assertAllClass(["cd %s && powershell -File sub/x.ps1" % S, "cd %s && ./sub/x.ps1" % S,
                             "cd %s && F=sub/x.ps1 powershell -File $F" % S], "prod-write")
