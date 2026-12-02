"""Round eight of the gate fixes: what the round seven verifier found against 22988b25 (2026-10-28).

Tests whose names start with test_control pass on 22988b25; the rest were written to fail there for
the reason their name gives. Fence tests decide as a run and as a recorded desk, in a temp store.
"""

from .test_round_five import RoundFive, WRITERS, CLEAN, DEPLOY, fwd

NL = chr(10)


class TestADotInAPathspecIsNotTheSourceCommand(RoundFive):
    """Row d08b29b1: git log -- . | grep after a plain absolute cd."""

    def setUp(self):
        super().setUp()
        self.d = self.tmp / "d"
        self.put("dispatch.py", "HOUSE = 'x'" + NL, self.d)
        self.D = fwd(self.d)

    def test_a_pathspec_dot_leaves_the_cd_readable(self):
        command = ('cd %s && git log --oneline -- . | grep -i x | head; PYTHONPATH="%s" py -c "import dispatch; print(1)"'
                   % (self.D, self.D))
        self.assertAllowed(command, cwd=str(self.scr))
        self.assertIsNotNone(action_class_dirs(command))

    def test_control_a_real_dot_source_is_still_refused(self):
        for command in ('cd %s && . ./f.sh; py -c "import store"' % self.D,
                        'cd %s; true && . f.sh; py -c "import store"' % self.D,
                        'cd %s && (. f.sh); py -c "import store"' % self.D):
            self.assertDenied(command, cwd=str(self.scr))
            self.assertIsNone(action_class_dirs(command), command)


class TestAWholeProgramIsOneOperand(RoundFive):
    """Row 13ba0ce5: a multi-line -c program with escaped quotes makes the line non-plain."""

    def test_a_program_with_escaped_quotes_and_newlines_is_plain(self):
        command = ('export PYTHONPATH="%s"; py -X utf8 -c "' + NL + 'import json, re, store' + NL
                   + "for m in re.finditer(r'[^" + chr(92) + '"]{0,2}x\', "x"): print(m)' + NL + '" | head -40') % self.S
        import action_class
        self.assertTrue(action_class.is_plain(command), command)
        self.assertAllowed(command, cwd=str(self.scr))

    def test_a_line_that_is_only_not_plain_does_not_claim_a_cd(self):
        for command in ('BASH_ENV=x py -c "import store"', 'ENV=x py -c "import store"'):
            (code, message), _ = self.both(command, cwd=str(self.scr))
            self.assertEqual(code, 2, command)
            self.assertNotIn("holds a cd", message, command)
            self.assertIn("not plain", message, command)

    def test_control_a_line_with_a_cd_still_says_so(self):
        (code, message), _ = self.both('cd t && py -c "import store"', cwd=str(self.scr))
        self.assertEqual(code, 2)
        self.assertIn("holds a cd", message)


class TestAHereDocumentHandedToPythonIsReadForItsImports(RoundFive):
    def setUp(self):
        super().setUp()
        self.t = self.tmp / "t"
        self.put("bm.py", DEPLOY, self.t)
        self.T2 = fwd(self.t)

    def test_a_heredoc_import_of_a_production_body_after_a_cd_is_prod_write(self):
        command = "cd %s && py - <<'EOF'" % self.T2 + NL + "import bm" + NL + "EOF"
        self.assertEqual(self.klass(command), "prod-write")

    def test_a_heredoc_import_of_a_production_body_in_the_working_directory_is_prod_write(self):
        self.put("bm.py", DEPLOY)
        self.assertEqual(self.klass("py - <<'EOF'" + NL + "import bm" + NL + "EOF"), "prod-write")

    def test_a_non_stdlib_heredoc_import_after_a_relative_cd_is_prod_write(self):
        self.assertEqual(self.klass("cd t && py - <<'EOF'" + NL + "import bm" + NL + "EOF"), "prod-write")

    def test_control_a_standard_library_heredoc_is_none(self):
        for command in ("py - <<'EOF'" + NL + "import json, sys" + NL + "print(1)" + NL + "EOF",
                        "cd %s && py - <<'EOF'" % self.T2 + NL + "import json" + NL + "EOF"):
            self.assertIsNone(self.klass(command), command)


def action_class_dirs(command):
    import action_class
    return action_class.literal_cd_directories(command)
