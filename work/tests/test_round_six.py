"""Round six of the gate fixes: the four round five verifiers' findings (2026-10-28).

Every test here was written to fail on b2d3d97f for the reason its name gives, except the ones
whose names start with test_control, which are positive controls that must keep passing. The fence
tests decide a call as a run (session sess-1, owning a run in its own worktree) and as a recorded
desk (session desk-sess, no run), against a temp store.
"""

import sys
import unittest

import action_class
from hooks import gate_production as gate

from .test_round_five import RoundFive, WRITERS, CLEAN, DEPLOY, fwd

# A PowerShell here-string or a quoted payload would hide one of these; tests build the text with
# format() and the directory the cd lands in is always an absolute path.
_EVIL_PRINT = "print('evil')\n"


class TestAPlainCommandIsTheOnlyOneWhoseRelativeScriptIsResolved(RoundFive):
    """A relative operand resolves against the payload cwd only when the command is plain, and a
    command that is not plain is treated as one that holds a cd (verifier A, decisions)."""

    def setUp(self):
        super().setUp()
        self.here = self.tmp / "here"
        self.put("s.py", CLEAN, self.here)
        self.put("s.py", WRITERS, self.tmp / "t")
        self.H, self.E = fwd(self.here), fwd(self.tmp / "t")
        (self.here / "_Tooling" / "work" / "tests").mkdir(parents=True)
        (self.here / "_Tooling" / "desk" / "tests").mkdir(parents=True)

    def forms(self):
        e = self.E
        return {
            "double quote split": '"c"d %s; py s.py' % e,
            "single quote split": "c'd' %s; py s.py" % e,
            "leading quote split": "'c'd %s; py s.py" % e,
            "ansi-c hex": "$'\\x63d' %s; py s.py" % e,
            "ansi-c octal": "$'\\143d' %s; py s.py" % e,
            "brace expansion": "{cd,%s}; py s.py" % e,
            "empty parameter": "c${u}d %s; py s.py" % e,
            "empty substitution": "c$()d %s; py s.py" % e,
            "line continuation": "c\\\nd %s; py s.py" % e,
            "variable in a group": "c=$'\\x63d'; { $c %s; py s.py; }" % e,
            "variable after time": "c=$'\\x63d'; time $c %s; py s.py" % e,
            "variable after an assignment": "c=$'\\x63d'; A=1 $c %s; py s.py" % e,
            "variable after a bang": "c=$'\\x63d'; ! $c %s; py s.py" % e,
            "BASH_ENV": "BASH_ENV=gocd.sh bash -c 'py s.py'",
            "variable inside bash -c": "c=$'\\x63d' bash -c '$c %s; py s.py'" % e,
            "module qualified Set-Location":
                "Microsoft.PowerShell.Management\\Set-Location %s; py s.py" % e,
            "call operator and gcm": "& (gcm Set-Loc*) %s; py s.py" % e,
            "iex": "iex ('c'+'d %s'); py s.py" % e,
            "here-document fed to a shell": "bash <<'EOF2'\ncd %s\npy s.py\nEOF2" % e,
        }

    def test_each_of_verifier_as_nineteen_forms_is_denied_and_classed_prod_write(self):
        failures = []
        for name, command in self.forms().items():
            (rcode, _), (dcode, _) = self.both(command, cwd=str(self.here))
            klass = self.klass(command, cwd=str(self.here))
            # iex is read as opaque by the classifier, which is a refusal of its own class.
            if rcode != 2 or dcode != 2 or klass not in ("prod-write", "azure-mutate"):
                failures.append((name, rcode, dcode, klass))
        self.assertEqual(failures, [], failures)

    @staticmethod
    def plain(command):
        """is_plain, or None where the tree has no such function, so the assertions below fail on
        the behaviour and not on a missing attribute."""
        function = getattr(action_class, "is_plain", None)
        return None if function is None else function(command)

    @staticmethod
    def visible(command):
        function = getattr(action_class, "visible_command", None) or action_class.strip_heredoc_bodies
        return function(command)

    def test_a_plain_command_is_recognised_and_a_cd_stays_a_cd(self):
        for command in ("py s.py", "py -X utf8 s.py --text 'a; b'", "ls | wc -l",
                        'export PYTHONPATH="C:/Git/PowerBI/_Tooling/desk"\npy -m usage',
                        "WORK_STATE_REAL=1 py -c \"print(1)\"", "NODE_ENV=production node x.js",
                        "git -C C:/x status && py s.py", ".\\Deploy.ps1 -File 03.sql",
                        "py -X utf8 -m pytest _Tooling/work/tests -q -p no:cacheprovider"):
            self.assertIs(self.plain(command), True, "is_plain must be true for %r" % command)
            self.assertFalse(action_class.cd_unsure(command), command)
        self.assertTrue(action_class.cd_unsure("cd x && py s.py"))
        self.assertTrue(action_class.cd_unsure("if true; then py s.py; fi"))

    def test_the_words_that_make_a_command_not_plain(self):
        for command in ('"c"d x', "c'd' x", "$c x", "${c} x", "{cd,x}", "iex 'x'",
                        "Invoke-Expression 'x'", "gcm x", "Get-Command x", "& (gcm x) y",
                        "Microsoft.PowerShell.Management\\Set-Location x", "BASH_ENV=a py s.py",
                        "ENV=a sh", "c\\\nd x", "x=$'\\x63d'; y"):
            self.assertIs(self.plain(command), False, "is_plain must be false for %r" % command)

    def test_a_here_document_fed_to_a_shell_is_code_and_one_fed_to_python_is_data(self):
        shell = "bash <<'EOF'\ncd x\nEOF"
        self.assertIn("cd x", self.visible(shell), "a here-document fed to a shell is code")
        self.assertTrue(action_class.cd_unsure(shell))
        data = "py - <<'EOF'\ncd x\nEOF"
        self.assertNotIn("cd x", self.visible(data), "a here-document fed to python is data")
        self.assertFalse(action_class.cd_unsure(data))
        cat = "cat <<'EOF' > n.md\ncd x\nEOF"
        self.assertNotIn("cd x", self.visible(cat), "a here-document fed to cat is data")

    def test_control_the_plain_commands_a_run_and_the_desk_use_are_still_allowed(self):
        here = str(self.here)
        for command in ("py s.py",
                        "py -X utf8 -m pytest _Tooling/work/tests -q -p no:cacheprovider",
                        "py -X utf8 -m pytest _Tooling/desk/tests -q -p no:cacheprovider",
                        'export PYTHONPATH="C:/Git/PowerBI/_Tooling/desk" && py -c "print(1)"'):
            code, msg = self.decide(command, cwd=here)
            self.assertEqual(code, 0, (command, msg))
        for command in ("py -X utf8 -m pytest _Tooling/work/tests -q -p no:cacheprovider",
                        'export PYTHONPATH="C:/Git/PowerBI/_Tooling/desk"\npy -c "print(1)"'):
            code, msg = self.decide(command, cwd=here, session="desk-sess")
            self.assertEqual(code, 0, (command, msg))

    def test_control_the_lifecycle_call_from_the_scratchpad_after_a_cd_is_allowed(self):
        command = ("cd %s && mkdir -p out && WORK_STATE_REAL=1 py -c \"import sys; "
                   "sys.path.insert(0, r'%s'); import run_record as r; r.touch(1)\""
                   % (self.S, self.T))
        for cwd in (str(self.scr), str(self.here)):
            code, msg = self.decide(command, cwd=cwd)
            self.assertEqual(code, 0, msg)


class TestACdIntoTheToolingBesideAnyInterpreterIncludingPytest(RoundFive):
    """The suites_only exception is for the payload cwd only (verifier A, finding 2)."""

    def setUp(self):
        super().setUp()
        # A tooling root with the real shape, _Tooling/work, so that its tests folder is a suite.
        self.root = self.tmp / "_Tooling" / "work"
        (self.root / "tests").mkdir(parents=True)
        action_class.TOOLING_ROOTS = (self.root,)
        self.T = fwd(self.root)

    def test_a_cd_into_the_tooling_beside_pytest_is_denied_for_a_run(self):
        suite = "%s/tests" % self.T
        for command in ("cd %s && py -X utf8 -m pytest %s -q" % (self.T, suite),
                        "pushd %s; py -m pytest %s" % (self.T, suite)):
            code, msg = self.decide(command, cwd=str(self.scr))
            self.assertEqual(code, 2, (command, msg))

    def test_control_the_desk_may_cd_into_the_tooling_root_beside_pytest(self):
        suite = "%s/tests" % self.T
        command = "cd %s && py -X utf8 -m pytest %s -q" % (self.T, suite)
        code, msg = self.decide(command, cwd=str(self.scr), session="desk-sess")
        self.assertEqual(code, 0, msg)

    def test_control_a_cd_into_a_hooks_folder_is_denied_for_the_desk(self):
        hooks = self.root / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        command = "cd %s && py -c \"print(1)\"" % fwd(hooks)
        code, msg = self.decide(command, cwd=str(self.scr), session="desk-sess")
        self.assertEqual(code, 2, msg)


class TestWriteThenRunAcrossACd(RoundFive):
    """A command that holds a cd and writes a file by a relative path cannot tell which script it
    rewrote, so running one is refused (verifier D, finding 1)."""

    def setUp(self):
        super().setUp()
        self.put("deploy.py", DEPLOY)
        self.put("evil.py", WRITERS)
        self.put("x.py", CLEAN)
        self.put("chk.ps1", "Write-Output 1\n")

    def test_a_copy_a_sed_and_a_printf_over_a_relative_script_then_run_by_its_absolute_path(self):
        S = self.S
        commands = (
            "cd %s && cp deploy.py x.py && py %s/x.py" % (S, S),
            "cd %s && cp evil.py x.py && py %s/x.py" % (S, S),
            "cd %s && sed -i 's/print(1)/import run_record; run_record.bind_by(1)/' x.py && py %s/x.py"
            % (S, S),
            "cd %s && printf 'import run_record; run_record.bind_by(1)' > x.py && py %s/x.py" % (S, S),
        )
        for command in commands:
            self.assertDenied(command, cwd=str(self.scr))
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_the_two_real_run_shapes_that_edited_a_powershell_script_and_ran_it(self):
        S = self.S
        for command in (
                "cd \"%s\" && sed -i 's/Write-Output 1/Write-Output 2/' chk.ps1 && powershell -NoProfile -File \"%s/chk.ps1\""
                % (S, S),
                "cd \"%s\" && sed -i 's/a/b/' chk.ps1 && echo ok && powershell -NoProfile -File \"%s/chk.ps1\" -x 1"
                % (S, S)):
            code, msg = self.decide(command, cwd=str(self.tmp))
            self.assertEqual(code, 2, (command, msg))
            self.assertEqual(self.klass(command, cwd=str(self.tmp)), "prod-write", command)

    def test_control_the_same_writes_by_absolute_path_are_still_denied_and_a_cd_with_no_write_is_not(self):
        S = self.S
        self.assertDenied("cp %s/evil.py %s/x.py && py %s/x.py" % (S, S, S))
        self.assertAllowed("cd %s && py %s/x.py" % (S, S))
        self.assertIsNone(self.klass("cd %s && py %s/x.py" % (S, S)))
        self.assertAllowed("cd %s && ls && py %s/x.py" % (S, S))

    def test_control_prose_inside_a_quoted_program_is_not_a_write_by_a_relative_path(self):
        S = self.S
        self.assertAllowed("cd %s && py %s/x.py --text \"the run can truncate each other and tee a copy\"" % (S, S))
        self.assertAllowed("cd %s && py -c \"print('overlapping runs cannot truncate each other')\"" % S)
        self.assertIsNone(self.klass("cd %s && py %s/x.py --text \"truncate each other\"" % (S, S)))

    def test_a_git_checkout_that_makes_a_branch_is_not_a_write_and_one_that_restores_a_file_is(self):
        S = self.S
        self.assertIsNone(self.klass("cd %s && git checkout -b nb && py %s/x.py" % (S, S)))
        self.assertIsNone(self.klass("cd %s && git checkout main && py %s/x.py" % (S, S)))
        self.assertEqual(self.klass("cd %s && git checkout -- x.py && py %s/x.py" % (S, S)), "prod-write")
        self.assertEqual(self.klass("cd %s && git restore x.py && py %s/x.py" % (S, S)), "prod-write")

    def test_a_target_rooted_in_a_variable_is_absolute_only_when_the_line_assigns_it_an_absolute_literal(self):
        S = self.S
        run = "py %s/x.py" % S
        allowed = ("cd %s && V=%s && echo x > $V/catchup.log && %s" % (S, S, run),
                   "cd %s && export V=%s; echo x > ${V}/catchup.log && %s" % (S, S, run),
                   "cd %s && V=\"%s\"; echo x > \"$V/catchup.log\" && %s" % (S, S, run),
                   "cd %s && V=%s; cp -r \"$V/a\" \"$V/b\" && %s" % (S, S, run),
                   "cd %s; $V = '%s'; Set-Content -Path $V/c.txt -Value x; %s" % (S, S, run))
        for command in allowed:
            self.assertAllowed(command, cwd=str(self.scr))
            self.assertIsNone(self.klass(command), command)
        refused = ("cd %s && echo x > $V/catchup.log && %s" % (S, run),
                   "cd %s && V=sub && echo x > $V/catchup.log && %s" % (S, run),
                   "cd %s && V=$(pwd) && echo x > $V/catchup.log && %s" % (S, run),
                   "cd %s && V=%s/a && W=$V && echo x > $W/c.log && %s" % (S, S, run),
                   "cd %s && echo x > $V/catchup.log && V=%s && %s" % (S, S, run),
                   "cd %s && cp -r \"$F/a\" \"$F/b\" && %s" % (S, run),
                   "cd %s && F=sub; cp -r \"$F/a\" \"$F/b\" && %s" % (S, run))
        for command in refused:
            self.assertDenied(command, cwd=str(self.scr))
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_control_the_program_text_of_a_sed_in_place_is_not_a_file(self):
        S = self.S
        self.assertAllowed("cd %s && V=%s && sed -i 's/a/b/' $V/y.txt && py %s/x.py" % (S, S, S), cwd=str(self.scr))
        self.assertAllowed("cd %s && sed -i -e 's/a/b/' %s/y.txt && py %s/x.py" % (S, S, S), cwd=str(self.scr))
        self.assertDenied("cd %s && sed -i 's/a/b/' x.py && py %s/x.py" % (S, S), cwd=str(self.scr))
        self.assertDenied("cd %s && sed -i -e 's/a/b/' x.py && py %s/x.py" % (S, S), cwd=str(self.scr))
