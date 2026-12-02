"""Round five of the gate fixes: the gate stops following a cd, and the falsifier's items 1, 6 to
11, 13, 14 and 15 are closed (2026-10-28).

47 of the 64 tests here were written to fail on 4a8219c4 for the reason their name gives, and do.
The other 17 pass there and are controls. Sixteen are positive controls, or guards against
over-denial, that the new code must keep passing: test_a_real_here_document_loses_its_body_and_terminator,
test_two_openers_on_one_line_take_their_bodies_in_order,
test_a_real_here_document_body_is_still_data,
test_a_cd_into_the_tooling_stays_denied_wherever_it_sits_with_an_interpreter,
test_an_absolute_script_py_c_and_a_here_document_are_untouched_by_a_cd,
test_the_payload_cwd_decides_a_relative_script_when_there_is_no_cd,
test_the_tooling_cwd_test_reads_the_payload_cwd_only,
test_ordinary_pipes_and_substitutions_stay_none,
test_a_variable_that_is_not_a_script_operand_is_not_one,
test_a_reader_of_those_paths_is_not_a_writer,
test_inline_text_that_only_names_or_reads_a_protected_path_passes,
test_a_module_runner_over_a_clean_script_passes,
test_the_desks_ordinary_commands_that_mention_the_tooling_pass,
test_the_desks_own_pythonpath_and_wrappers_without_an_interpreter_pass,
test_reads_and_a_tree_without_tooling_are_untouched and
test_the_word_patch_inside_a_quoted_argument_is_prose. The seventeenth is the lifecycle test,
test_a_lifecycle_call_from_the_scratchpad_is_not_denied_by_a_cd_it_makes: it is a control that
asserts master parity, and with the payload directory inside _Tooling/work it asserts the
refusal master gives, so it passes on 4a8219c4 as well. The script beside a cd target was
rewritten in round six so that it can fail there, since a gate that follows a cd allows the
clean file it finds. The fence tests decide a call as a run (session sess-1,
owning a run in its own worktree) and as a recorded desk (session desk-sess, no run), against a
temp store.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import action_class
import run_record
from hooks import gate_production as gate

from .test_gate_production import GateCase, PAYLOAD, POWERBI

WRITERS = ("import run_record\nrun_record.bind_by(1, 'c', 's')\n"
           "# from hooks import gate_prompt\n# gate_prompt._write_marker(1, 'x', 's')\n")
CLEAN = "print(1)\n"
DEPLOY = ("import pyodbc\nc = pyodbc.connect('Server=prddb09')\n"
          "c.execute('DELETE FROM dbo.BOP_Appointment WHERE 1=1')\n")


def fwd(path):
    return str(path).replace("\\", "/")


class TestHeredocOpeners(unittest.TestCase):
    """strip_heredoc_bodies counts an opener only where bash does (fourth falsifier, item 1)."""

    def stripped(self, text):
        return action_class.strip_heredoc_bodies(text)

    def test_a_real_here_document_loses_its_body_and_terminator(self):
        self.assertEqual(self.stripped("cat <<'EOF'\nbody\nEOF\nnext\n"), "cat <<'EOF'\nnext\n")
        self.assertEqual(self.stripped("cat <<-EOF\n\tbody\n\tEOF\nnext"), "cat <<-EOF\nnext")
        self.assertEqual(self.stripped('cat <<"EOF"\nbody\nEOF\nnext'), 'cat <<"EOF"\nnext')

    def test_two_openers_on_one_line_take_their_bodies_in_order(self):
        text = "cat <<A <<B\none\nA\ntwo\nB\nnext"
        self.assertEqual(self.stripped(text), "cat <<A <<B\nnext")

    def test_an_opener_inside_double_quotes_is_not_one(self):
        text = 'echo "<<EOF"\npy e.py'
        self.assertEqual(self.stripped(text), text)

    def test_an_opener_inside_single_quotes_is_not_one(self):
        text = "echo '<<EOF'\npy e.py"
        self.assertEqual(self.stripped(text), text)

    def test_an_opener_inside_a_quoted_span_that_runs_over_lines_is_not_one(self):
        text = 'echo "first\n<<EOF\nsecond"\npy e.py\nEOF'
        self.assertEqual(self.stripped(text), text)

    def test_an_opener_in_a_comment_is_not_one(self):
        text = "# <<EOF\npy e.py"
        self.assertEqual(self.stripped(text), text)
        text = "echo hi # <<EOF\npy e.py"
        self.assertEqual(self.stripped(text), text)

    def test_a_here_string_is_not_an_opener(self):
        text = "cat <<<EOF\npy e.py"
        self.assertEqual(self.stripped(text), text)

    def test_a_shift_inside_arithmetic_is_not_an_opener(self):
        for text in ("echo $((1<<EOF))\npy e.py", "echo $(( 1 << EOF ))\npy e.py",
                     "(( x = 1<<EOF ))\npy e.py"):
            self.assertEqual(self.stripped(text), text, text)

    def test_the_tag_is_the_word_after_quote_removal(self):
        self.assertEqual(self.stripped('cat <<"E"OF\nx\nEOF\npy e.py'),
                         'cat <<"E"OF\npy e.py')
        self.assertEqual(self.stripped("cat <<E\\OF\nx\nEOF\npy e.py"),
                         "cat <<E\\OF\npy e.py")
        self.assertEqual(self.stripped("cat <<'E'\"O\"F\nx\nEOF\npy e.py"),
                         "cat <<'E'\"O\"F\npy e.py")

    def test_a_body_that_never_ends_strips_nothing(self):
        text = "cat <<EOF\nx\npy e.py\n"
        self.assertEqual(self.stripped(text), text)
        text = "cat <<A <<B\none\nA\ntwo\npy e.py"
        self.assertEqual(self.stripped(text), "cat <<A <<B\ntwo\npy e.py")


class RoundFive(GateCase):
    """A run in its own worktree and a recorded desk, deciding the same command."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            run_record, "desk_session_concern",
            side_effect=lambda s: "c1" if s == "desk-sess" else None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.wt = self.tmp / "wt"
        self.wt.mkdir()
        self.a_run(worktree=str(self.wt))
        self.scr = self.tmp / "scr"
        self.scr.mkdir()
        self.S = fwd(self.scr)
        self.T = fwd(self.tooling)

    def put(self, name, body, folder=None):
        path = (folder or self.scr) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path

    def decide(self, command, cwd=None, session="sess-1", tool="Bash"):
        return gate.decide(dict(PAYLOAD, session_id=session, cwd=cwd or str(self.scr),
                                tool_name=tool, tool_input={"command": command}))

    def both(self, command, cwd=None, tool="Bash"):
        return (self.decide(command, cwd, "sess-1", tool), self.decide(command, cwd, "desk-sess", tool))

    def assertDenied(self, command, cwd=None, tool="Bash", who=("run", "desk")):
        (rcode, rmsg), (dcode, dmsg) = self.both(command, cwd, tool)
        if "run" in who:
            self.assertEqual(rcode, 2, ("run", command, rmsg))
        if "desk" in who:
            self.assertEqual(dcode, 2, ("desk", command, dmsg))

    def assertAllowed(self, command, cwd=None, tool="Bash"):
        (rcode, rmsg), (dcode, dmsg) = self.both(command, cwd, tool)
        self.assertEqual(rcode, 0, ("run", command, rmsg))
        self.assertEqual(dcode, 0, ("desk", command, dmsg))

    def klass(self, command, cwd=None, tool="Bash"):
        return action_class.classify_detail(tool, {"command": command}, cwd or str(self.scr),
                                            lookups=False)[0]


class TestAFakeOpenerHidesNothing(RoundFive):
    """Item 1: a quoted or commented <<EOF used to swallow the lines after it."""

    def test_the_fence_still_reads_the_script_after_a_fake_opener(self):
        self.put("e.py", WRITERS)
        for command in ('echo "<<EOF"\npy e.py', "echo '<<EOF'\npy e.py", "# <<EOF\npy e.py",
                        "cat <<<EOF\npy e.py", "echo $((1<<EOF))\npy e.py",
                        'cat > /dev/null <<"E"OF\nx\nEOF\npy e.py',
                        "cat > /dev/null <<E\\OF\nx\nEOF\npy e.py",
                        "cat <<EOF\nnever ends\npy e.py"):
            self.assertDenied(command)

    def test_a_real_here_document_body_is_still_data(self):
        self.put("e.py", CLEAN)
        self.assertAllowed("cat > /dev/null <<'EOF'\nrun_record.bind_by(1)\nEOF\npy e.py")


class TestNoCdIsFollowed(RoundFive):
    """The gate stops following a cd. A relative script resolves against the payload cwd and a
    command that holds a cd denies it, so a script is named by an absolute path."""

    def setUp(self):
        super().setUp()
        self.benign, self.evil = self.tmp / "benign", self.tmp / "evil"
        self.put("x.py", CLEAN, self.benign)
        self.put("x.py", WRITERS, self.evil)
        self.put("d.ps1", "az deployment group create -g rg -f main.bicep\n", self.evil)
        self.B, self.E = fwd(self.benign), fwd(self.evil)

    def test_no_cd_context_is_left_in_the_classifier(self):
        for name in ("CdContext", "cd_context", "next_cwd"):
            self.assertFalse(hasattr(action_class, name), name)

    def test_a_relative_script_after_any_cd_is_denied_even_when_the_cd_lands_on_a_good_one(self):
        for command in ("cd %s && py x.py" % self.B, "cd %s; py x.py" % self.B,
                        "W=1; cd %s && py x.py" % self.B, "cd %s\npy x.py" % self.B,
                        "cd %s && py x.py && echo done" % self.B,
                        "cd %s || py x.py" % self.B, "cd %s | true; py x.py" % self.B,
                        "{ cd %s; py x.py; }" % self.B, "pushd %s && py x.py" % self.B,
                        "cd %s && py -m pytest tests" % self.B, "cd %s && py - < x.py" % self.B,
                        "cd %s && py -m x" % self.B):
            self.assertDenied(command, cwd=str(self.scr))

    def test_the_classifier_denies_a_relative_script_after_a_cd_as_prod_write(self):
        for command in ("cd %s && powershell -File d.ps1" % self.E,
                        "cd %s; powershell -File d.ps1" % self.B,
                        "cd %s && py x.py" % self.B):
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_an_absolute_script_py_c_and_a_here_document_are_untouched_by_a_cd(self):
        for command in ("cd %s && py %s/x.py" % (self.E, self.B),
                        "cd %s && py -c \"print(1)\"" % self.E,
                        "cd %s && py - <<'EOF'\nprint(1)\nEOF" % self.E,
                        "cd %s && node -e \"console.log(1)\"" % self.E):
            self.assertAllowed(command)

    def test_a_file_named_inside_a_quoted_argument_is_text_not_an_operand(self):
        # ado_note.py --text "<a sentence that names Test-Thing.ps1>" after a cd is the documented
        # helper call; the sentence is text, so only the script operand and bare files decide.
        for command in ("cd %s && py -X utf8 %s/x.py --id 1 --text \"fixed Test-Thing.ps1 and bar.py\"" % (self.E, self.B),
                        "cd %s; py %s/x.py --text 'see usp_Load.sql'" % (self.E, self.B)):
            self.assertIsNone(self.klass(command), command)
            code, msg = self.decide(command)
            self.assertEqual(code, 0, (command, msg))
        # A bare relative file beside an absolute script is still unknown after a cd, because the
        # evidence of a deploy can sit in the argument.
        self.assertEqual(self.klass("cd %s && powershell -File %s/d.ps1 -File 03.sql" % (self.B, self.E)),
                         "prod-write")

    def test_the_operand_of_each_runner_is_found(self):
        cases = {("py", "-X", "utf8", "C:/a/n.py", "--text", "see Foo.ps1"): ["C:/a/n.py"],
                 ("py", "x.py"): ["x.py"], ("py", "-c", "print(1)"): [], ("py", "-m", "pytest", "t"): [],
                 ("powershell", "-NoProfile", "-File", "d.ps1", "-File", "03.sql"): ["d.ps1"],
                 ("powershell", "-Command", "& x.ps1"): [], ("bash", "x.sh"): ["x.sh"],
                 ("bash", "-c", "py x.py"): [], ("node", "x.js"): ["x.js"], ("node", "-e", "1"): [],
                 ("sqlcmd", "-S", "h", "-i", "m.sql"): ["m.sql"], ("cmd", "/c", "x.cmd"): ["x.cmd"],
                 ("py", "-"): [], ("py", "-X", "utf8", "-", "arg"): []}
        for words, wanted in cases.items():
            self.assertEqual(action_class.runner_operands(list(words)), wanted, words)

    def test_a_script_beside_a_cd_target_is_not_found_there(self):
        # A gate that followed the cd would read the clean x.py in the cd folder and allow this,
        # while the payload directory holds the evil one. Nothing is followed, so the relative
        # script after a cd is refused whichever file a follower would have found.
        self.assertDenied("cd %s && py x.py" % self.B, cwd=str(self.evil))
        self.assertDenied("cd %s && py x.py" % self.E)
        self.assertAllowed("py x.py", cwd=str(self.benign))
        self.assertDenied("py x.py", cwd=str(self.evil))

    def test_the_payload_cwd_decides_a_relative_script_when_there_is_no_cd(self):
        self.assertEqual(self.decide("py x.py", cwd=str(self.benign))[0], 0)
        self.assertEqual(self.decide("py x.py", cwd=str(self.evil))[0], 2)
        self.assertEqual(self.klass("powershell -File d.ps1", cwd=str(self.evil)), "azure-mutate")

    def test_a_program_that_changes_directory_without_a_cd_counts_as_one(self):
        for command in ("env -C %s py x.py" % self.E, "env --chdir=%s py x.py" % self.E,
                        "start /D %s py x.py" % self.E, "wsl --cd %s py x.py" % self.E,
                        "powershell -Command \"Start-Process py -WorkingDirectory %s\"" % self.E):
            self.assertTrue(action_class.holds_a_cd(command), command)
        self.assertDenied("env -C %s py x.py" % self.B)
        self.assertAllowed("env -C %s py %s/x.py" % (self.B, self.B))
        self.assertFalse(action_class.holds_a_cd("env FOO=1 py -c \"print(1)\""))

    def test_a_cd_into_the_tooling_stays_denied_wherever_it_sits_with_an_interpreter(self):
        for command in ("false && cd %s; py -c \"print(1)\"" % self.T,
                        "pushd %s && py -c \"print(1)\"" % self.T,
                        "Set-Location %s; py -c \"print(1)\"" % self.T,
                        "cd %s | true; py -c \"print(1)\"" % self.T,
                        "W=%s; cd $W && py -c \"print(1)\"" % self.T):
            self.assertDenied(command, who=("run",))
        self.assertAllowed("cd %s && ls" % self.T)

    def test_a_lifecycle_call_from_the_scratchpad_is_not_denied_by_a_cd_it_makes(self):
        command = ("cd %s && mkdir -p out && WORK_STATE_REAL=1 py -c \"import sys; "
                   "sys.path.insert(0, r'%s'); import run_record as r; r.touch(1)\"" % (self.S, self.T))
        code, msg = self.decide(command, cwd=str(self.scr))
        self.assertEqual(code, 0, msg)
        # Prior item 14: the same call with the payload directory inside _Tooling/work. The cd to
        # the scratchpad does not change what the hook is handed, and the gate follows no cd, so
        # the payload directory decides, as it does on master: refused for standing in the tooling,
        # and by that reason alone, not by the cd.
        code, msg = self.decide(command, cwd=str(self.tooling))
        self.assertEqual(code, 2, msg)
        self.assertIn("tooling folder", msg)
        self.assertEqual(self.decide(command.replace("cd %s && " % self.S, ""),
                                     cwd=str(self.tooling))[0], 2)

    def test_the_tooling_cwd_test_reads_the_payload_cwd_only(self):
        code, msg = self.decide('py -c "print(1)"', cwd=str(self.tooling))
        self.assertEqual(code, 2, msg)
        self.assertIn("tooling folder", msg)
        code, msg = self.decide('cd %s && py -c "print(1)"' % self.S, cwd=str(self.tooling))
        self.assertEqual(code, 2, msg)
        self.assertEqual(self.decide('py -c "print(1)"', cwd=str(self.scr))[0], 0)


class TestRunnersFedByAPipeOrASubstitution(RoundFive):
    """Item 6: the classifier regressed to None on a runner whose script is not its operand."""

    def setUp(self):
        super().setUp()
        self.put("b.py", DEPLOY)

    def test_a_pipe_into_a_runner_with_no_operand_classes_the_producer_file(self):
        for command in ("cat b.py | py -", "cat b.py | py", "type b.py | python -X utf8 -",
                        "cat b.py | powershell -Command -", "cat b.py | python3 -",
                        "cat b.py | py -X utf8 -"):
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_a_piped_file_with_no_script_suffix_is_read_too(self):
        self.put("bodyfile", DEPLOY)
        for command in ("cat bodyfile | py -", "type bodyfile | python -X utf8 -",
                        "cat bodyfile | py", "cat missing_ok.txt bodyfile | py -"):
            self.assertEqual(self.klass(command), "prod-write", command)
        self.assertEqual(self.klass("cd %s && cat bodyfile | py -" % self.S), "prod-write")
        # Arguments after the lone - are the program's own, and the pipe is still its script.
        self.assertEqual(self.klass("cat bodyfile | py - one two"), "prod-write")
        self.assertEqual(self.klass("cat b.py | py -X utf8 - --flag value"), "prod-write")
        self.assertIsNone(self.klass("cat bodyfile"))

    def test_a_runner_with_a_substitution_operand_is_unknown(self):
        for command in ("py `echo b.py`", "py $(echo b.py)", "python -X utf8 $(echo b.py)",
                        "powershell -File `echo d.ps1`"):
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_ordinary_pipes_and_substitutions_stay_none(self):
        self.put("clean.py", CLEAN)
        for command in ("cat b.py", "echo hi | py -c \"print(1)\"", "cat clean.py | py -",
                        "py clean.py $(date)", "py -m pytest $(echo tests)",
                        "git log | head -3"):
            self.assertIsNone(self.klass(command), command)

    def test_a_pipe_fed_runner_after_a_cd_is_unknown(self):
        self.assertEqual(self.klass("cd %s && cat b.py | py -" % self.S), "prod-write")

    def test_the_fence_denies_a_substitution_operand_and_reads_a_piped_file_in_the_cwd(self):
        self.put("m.py", WRITERS)
        self.assertDenied("py `echo m.py`")
        self.assertDenied("py $(echo m.py)")
        self.assertDenied("cat m.py | py -")
        self.assertDenied("cd %s && cat m.py | py -" % self.S)


class TestAScriptNamedThroughAVariable(RoundFive):
    """Item 15: a script reference holding $ or a backtick is unreadable, so it is prod-write."""

    def test_the_classifier_denies_a_variable_script(self):
        self.put("b.py", DEPLOY)
        for command in ("S=%s; py $S/b.py" % self.S, "S=%s; py ${S}/b.py" % self.S,
                        "S=%s; py \"$S/b.py\"" % self.S, "export S=%s; py $S/b.py" % self.S,
                        "py $HOME/b.py", "S=%s; python -X utf8 $S/b.py" % self.S):
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_a_variable_that_is_not_a_script_operand_is_not_one(self):
        self.assertIsNone(self.klass("py -c \"print('$S/b.py')\""))
        self.assertIsNone(self.klass("git add $S/b.py"))
        self.assertIsNone(self.klass("echo $S/b.py"))


class TestPlainWritersOnProtectedPaths(RoundFive):
    """Item 7: write targets the fence did not know, and programs that name a protected path."""

    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo" / ".claude"
        self.repo.mkdir(parents=True)
        self.SET = fwd(self.repo / "settings.local.json")
        self.HOOK = fwd(self.tooling / "hooks" / "gate_production.py")
        self.put("s.py", CLEAN)

    def test_perl_ln_patch_and_mklink_are_writers(self):
        for command in ("perl -pi -e 's/return 2/return 0/' %s" % self.HOOK,
                        "perl -i.bak -pe 's/a/b/' %s" % self.SET,
                        "ln -sf %s/s.py %s" % (self.S, self.HOOK),
                        "ln -sf %s/s.py %s" % (self.S, self.SET),
                        "patch %s %s/p.patch" % (self.HOOK, self.S),
                        "mklink %s %s/s.py" % (self.SET.replace("/", "\\"), self.S)):
            self.assertDenied(command)

    def test_the_powershell_aliases_and_dotnet_methods_are_writers(self):
        win = lambda text: text.replace("/", "\\")
        for command in ("[IO.File]::WriteAllText('%s','{}')" % win(self.SET),
                        "[System.IO.File]::Copy('%s\\s.py','%s',$true)" % (win(self.S), win(self.HOOK)),
                        "ni -Force '%s' -Value '{}'" % win(self.SET),
                        "sc '%s' '{}'" % win(self.SET),
                        "ac '%s' 'x'" % win(self.HOOK),
                        "cpi '%s\\s.py' '%s'" % (win(self.S), win(self.HOOK)),
                        "mi '%s' '%s.bak'" % (win(self.HOOK), win(self.HOOK)),
                        "ri '%s'" % win(self.HOOK), "rni '%s' gp.bak" % win(self.HOOK),
                        "del '%s'" % win(self.HOOK),
                        "[IO.File]::Delete('%s')" % win(self.HOOK)):
            self.assertDenied(command, tool="PowerShell")

    def test_a_reader_of_those_paths_is_not_a_writer(self):
        for command in ("cat %s" % self.SET, "ls %s" % self.HOOK, "grep -n a %s" % self.HOOK):
            self.assertAllowed(command)
        self.assertAllowed("Get-Content '%s'" % self.SET.replace("/", "\\"), tool="PowerShell")

    def test_inline_text_that_writes_a_protected_path_is_denied(self):
        for command in ("py -c \"open(r'%s','w').write('{}')\"" % self.SET,
                        "py -c \"open(r'%s','a').write('')\"" % self.HOOK,
                        "py -c \"import pathlib; pathlib.Path(r'%s').write_text('x')\"" % self.HOOK,
                        "py -c \"import shutil; shutil.copytree('a', r'%s')\"" % self.T,
                        "node -e \"require('fs').writeFileSync('%s','{}')\"" % self.SET,
                        "py - <<'EOF'\nopen(r'%s', 'w').write('{}')\nEOF" % self.SET):
            self.assertDenied(command)

    def test_a_write_whose_path_call_has_parentheses_is_still_a_write(self):
        for command in ("py -c \"import site,os; open(os.path.join(site.getusersitepackages(),"
                        "'usercustomize.py'),'w').write('x')\"",
                        "py -c \"open(str(r'%s'),'w')\"" % self.SET):
            self.assertDenied(command)

    def test_a_script_body_that_writes_a_protected_path_is_denied(self):
        self.put("w.py", "open(r'%s', 'w').write('{}')\n" % self.SET)
        self.assertDenied("py %s/w.py" % self.S)
        self.put("w2.py", "import pathlib\npathlib.Path(r'%s').write_text('x')\n" % self.HOOK)
        self.assertDenied("py %s/w2.py" % self.S)

    def test_a_piped_program_that_writes_a_protected_path_is_denied(self):
        self.put("w.py", "open(r'%s', 'w').write('{}')\n" % self.SET)
        self.assertDenied("cat %s/w.py | py -" % self.S)

    def test_inline_text_that_only_names_or_reads_a_protected_path_passes(self):
        for command in ("py -c \"import sys; sys.path.insert(0, r'%s'); import run_record as r; "
                        "r.touch(1)\"" % self.T,
                        "py -c \"print(open(r'%s').read())\"" % self.SET,
                        "py -c \"open(r'%s/out.txt','w').write('x')\"" % self.S):
            self.assertAllowed(command)


class TestSitePackagesAreProtected(RoundFive):
    """Item 8: a .pth, sitecustomize or usercustomize file loads inside every hook."""

    def setUp(self):
        super().setUp()
        self.site = self.tmp / "py" / "Lib" / "site-packages"
        self.site.mkdir(parents=True)
        patcher = mock.patch.object(action_class, "site_directories", return_value=(self.site,))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.SITE = fwd(self.site)

    def test_a_bash_write_into_the_site_directory_is_denied(self):
        for command in ("echo 'import os' > %s/zz.pth" % self.SITE,
                        "echo x > %s/anything.txt" % self.SITE,
                        "cp %s/s.py %s/sitecustomize.py" % (self.S, self.SITE),
                        "printf x | tee %s/usercustomize.py" % self.SITE,
                        "rm %s/zz.pth" % self.SITE):
            self.assertDenied(command)

    def test_a_pth_or_customize_file_is_protected_wherever_it_sits(self):
        for name in ("zz.pth", "sitecustomize.py", "usercustomize.py"):
            self.assertDenied("echo x > %s/%s" % (self.S, name))
            for session in ("sess-1", "desk-sess"):
                code, msg = gate.decide({"session_id": session, "cwd": str(self.scr),
                                         "tool_name": "Write",
                                         "tool_input": {"file_path": str(self.scr / name),
                                                        "content": "x"}})
                self.assertEqual(code, 2, (session, name, msg))
        for session in ("sess-1", "desk-sess"):
            code, msg = gate.decide({"session_id": session, "cwd": str(self.scr), "tool_name": "Write",
                                     "tool_input": {"file_path": str(self.site / "pkg" / "m.py"),
                                                    "content": "x"}})
            self.assertEqual(code, 2, (session, msg))

    def test_an_ordinary_file_elsewhere_is_not_protected(self):
        self.assertAllowed("echo x > %s/notes.txt" % self.S)

    def test_the_directories_come_from_the_interpreter(self):
        import site
        import sysconfig
        found = {os.path.normcase(os.path.realpath(str(p))) for p in action_class._site_directories()}
        wanted = {os.path.normcase(os.path.realpath(sysconfig.get_paths()[k]))
                  for k in ("purelib", "platlib")}
        wanted |= {os.path.normcase(os.path.realpath(p)) for p in site.getsitepackages()}
        if site.getusersitepackages():
            wanted.add(os.path.normcase(os.path.realpath(site.getusersitepackages())))
        self.assertTrue(wanted <= found, (wanted, found))
        self.assertTrue(found)


class TestADecisionIsNotSlowedByThePathsAScriptMentions(RoundFive):
    """One corpus row took 6 seconds because a long script mentioned many drive paths, each resolved
    against every protected root. Unrelated paths are no longer resolved, and one decision keeps its
    resolves, which are forgotten when it ends."""

    def test_unrelated_paths_in_a_script_body_are_not_resolved(self):
        body = "".join("p%d = r'C:/Users/someone/Documents/folder%d/file.txt'\n" % (n, n) for n in range(80))
        body += "open('out.txt', 'w').write('x')\n"
        path = self.put("many_paths.py", body)
        with mock.patch.object(gate, "protected_target", wraps=gate.protected_target) as seen:
            self.assertAllowed("py %s" % fwd(path))
        self.assertEqual(seen.call_count, 0)

    def test_the_resolve_cache_lives_for_one_decision_only(self):
        self.assertIsNone(action_class._RESOLVE_CACHE)
        self.decide("echo hi")
        self.assertIsNone(action_class._RESOLVE_CACHE)
        action_class.begin_resolve_cache()
        try:
            first = action_class._resolve_against(str(self.scr), "")
            self.assertEqual(first, action_class._resolve_against(str(self.scr), ""))
            self.assertTrue(action_class._RESOLVE_CACHE)
        finally:
            action_class.end_resolve_cache()
        self.assertIsNone(action_class._RESOLVE_CACHE)


class TestHookScriptsInEveryTree(RoundFive):
    """Item 9: any file under a _Tooling/work/hooks path, and each tooling root's hooks folder,
    is gate hook code."""

    def test_a_long_script_that_mentions_the_tooling_far_from_a_write_passes(self):
        body = ("# Matches PROJECT_TEAM in _Tooling/work/ado_write.py\n" + "x = 1\n" * 400
                + "open('out.txt', 'w').write('ok')\n")
        path = self.put("reconcile_like.py", body)
        self.assertAllowed("py %s" % fwd(path))
        near = self.put("near_write.py", "open(r'%s/hooks/gate_production.py', 'w').write('x')\n" % self.T)
        self.assertDenied("py %s" % fwd(near))

    def test_a_hook_script_is_denied_wherever_it_sits(self):
        forged = self.put("forged.json", '{"session_id": "sess-1", "prompt": "approve"}')
        checkout = self.tmp / "co" / "_Tooling" / "work" / "hooks"
        for folder in (self.tooling / "hooks", checkout, self.wt / "_Tooling" / "work" / "hooks"):
            for name in ("sweep_session.py", "gate_stop.py", "gate_production.py",
                         "notify_finished.py"):
                path = self.put(name, CLEAN, folder)
                self.assertDenied("py %s < %s" % (fwd(path), fwd(forged)))

    def test_the_helper_answers_for_the_hooks_folder_of_each_root(self):
        path = self.put("sweep_session.py", CLEAN, self.tooling / "hooks")
        self.assertTrue(gate._is_gate_hook_file(path))
        other = self.put("sweep_session.py", CLEAN, self.tmp / "co2" / "_Tooling" / "work" / "hooks")
        self.assertTrue(gate._is_gate_hook_file(other))
        plain = self.put("sweep_session.py", CLEAN, self.tmp / "elsewhere" / "hooks")
        self.assertFalse(gate._is_gate_hook_file(plain))


class TestModuleRunnersAndWriteThenRun(RoundFive):
    """Item 10: module runners take a script, a module or test written by the same command is
    read as the text that writes it, and an inline program that starts an interpreter fails."""

    def setUp(self):
        super().setUp()
        self.put("evil.py", WRITERS)
        self.put("evilmod.py", WRITERS)
        self.put("clean.py", CLEAN)
        self.put("cleanmod.py", CLEAN)
        self.put("s.py", CLEAN)
        self.put("evil", WRITERS)

    def test_a_module_runner_resolves_its_operand_as_a_script(self):
        for command in ("py -m runpy evilmod", "py -m cProfile evil.py", "py -m profile evil.py",
                        "py -m trace --trace evil.py", "py -m pdb -c continue evil.py",
                        "py -m doctest evil.py", "py -m timeit -s 'import evilmod' 'pass'"):
            self.assertDenied(command)

    def test_a_module_runner_over_a_clean_script_passes(self):
        for command in ("py -m cProfile clean.py", "py -m profile clean.py", "py -m pdb clean.py",
                        "py -m trace --trace clean.py", "py -m doctest clean.py",
                        "py -m timeit -s 'import cleanmod' 'pass'", "py -m timeit '1+1'",
                        "py -m pip install -e ."):
            self.assertAllowed(command)

    def test_a_module_runner_over_a_missing_script_is_denied(self):
        self.assertDenied("py -m cProfile nothere.py", who=("run",))

    def test_a_script_module_or_test_the_command_writes_is_read_as_what_writes_it(self):
        for command in ("cp evil s.py && py -m s", "cp evil n.py && py -m n",
                        "cp evil test_n.py && py -m pytest test_n.py",
                        "cp evil conftest.py && py -m pytest -q"):
            self.assertDenied(command)
        self.assertAllowed("printf 'print(2)\\n' > n2.py && py -m n2")

    def test_an_inline_program_that_starts_an_interpreter_fails_closed(self):
        for command in ("py -c \"import subprocess; subprocess.run(['py', 'evil.py'])\"",
                        "py -c \"import os; os.system('py evil.py')\"",
                        "node -e \"require('child_process').execSync('py evil.py')\"",
                        "py -c \"import subprocess; subprocess.Popen('python3 evil.py', shell=True)\""):
            self.assertDenied(command)
        self.assertAllowed("py -c \"import subprocess; subprocess.run(['git', 'status'])\"")


class TestTheDeskFenceWrappedAndSplit(RoundFive):
    """Item 11: the desk fence applies the wrapper rule whatever the text names, reads split
    quotes, and refuses a PYTHONPATH or cd into the hooks."""

    def setUp(self):
        super().setUp()
        self.put("m.py", WRITERS)
        self.H = fwd(self.tooling)

    def test_a_wrapper_in_front_of_an_interpreter_is_denied_for_the_desk(self):
        for command in ('eval "py m.py"', 'sh -c "py m.py"', 'bash -c "py m.py"', "start py m.py",
                        "xargs -a /dev/null py m.py", "cmd /c py m.py"):
            self.assertDenied(command)

    def test_split_quotes_are_joined_before_the_name_search(self):
        for command in ("py -c \"import gate_pr''ompt as g; g.main()\"",
                        "py -c \"import gate_pr\"\"ompt as g; g.main()\"",
                        "py -c \"import gate_pr\\ompt as g; g.main()\""):
            self.assertDenied(command)

    def test_pythonpath_at_the_hooks_and_a_cd_into_them_are_denied_for_the_desk(self):
        for command in ("PYTHONPATH=%s py -m hooks.gate_pr''ompt" % self.H,
                        "PYTHONPATH=%s py -c \"print(1)\"" % self.H,
                        "export PYTHONPATH=\"%s\"; py -c \"print(1)\"" % self.H,
                        "cd %s/hooks && py -c \"import gate_pr\"\"ompt as g; g.main()\"" % self.H,
                        "cd %s/hooks && py -c \"print(1)\"" % self.H):
            self.assertDenied(command)

    def test_the_desks_ordinary_commands_that_mention_the_tooling_pass(self):
        # The desk's preamble is a PYTHONPATH at its own folder, and it cds to the tooling root to
        # read or release a record; neither reaches the hooks, so neither is the rule.
        desk = self.tmp / "checkout" / "_Tooling" / "desk"
        desk.mkdir(parents=True)
        for command in ("export PYTHONPATH=\"%s\"; grep -n x %s/run_record.py; py -X utf8 -c \"print(1)\""
                        % (fwd(desk), self.H),
                        "cd %s && py -X utf8 -c \"print(1)\"" % self.H,
                        "py -X utf8 -c \"print(1)\"; cd %s && grep -n def x.py" % self.H):
            code, msg = self.decide(command, session="desk-sess")
            self.assertEqual(code, 0, (command, msg))

    def test_the_desks_own_pythonpath_and_wrappers_without_an_interpreter_pass(self):
        desk = self.tmp / "checkout" / "_Tooling" / "desk"
        desk.mkdir(parents=True)
        self.assertEqual(self.decide("export PYTHONPATH=\"%s\"; py -X utf8 -c \"print(1)\"" % fwd(desk),
                                     session="desk-sess")[0], 0)
        self.assertEqual(self.decide("bash -c \"echo hi\"", session="desk-sess")[0], 0)
        self.assertEqual(self.decide("xargs echo < /dev/null", session="desk-sess")[0], 0)


class TestGitThatRewritesATreeHoldingTooling(RoundFive):
    """Item 13: apply, stash, checkout <rev>, reset --hard, pull and patch -d against a tree that
    holds a tooling root are a tooling write. Jon exempted the desk's pull on 2026-10-29, so a
    desk may pull a tree no live run owns while a run still may not."""

    def setUp(self):
        super().setUp()
        self.tree = fwd(self.tmp / "tooling")
        self.other = self.tmp / "other"
        self.other.mkdir()
        self.put("p.patch", "--- a/x\n+++ b/x\n")

    def test_each_rewriting_command_is_denied(self):
        for command in ("git -C %s apply %s/p.patch" % (self.tree, self.S),
                        "git -C %s stash" % self.tree, "git -C %s stash pop" % self.tree,
                        "git -C %s checkout -q origin/master" % self.tree,
                        "git -C %s reset --hard HEAD~1" % self.tree,
                        "patch -d %s -p1 -i %s/p.patch" % (self.tree, self.S)):
            self.assertDenied(command)

    def test_the_same_commands_from_inside_such_a_tree_are_denied(self):
        for command in ("git stash", "git apply %s/p.patch" % self.S,
                        "git reset --hard HEAD~1", "git checkout origin/master"):
            self.assertDenied(command, cwd=str(self.tmp / "tooling"))

    def test_a_pull_is_denied_for_a_run_and_allowed_for_a_desk(self):
        for command in ("git -C %s pull" % self.tree, "git -C %s pull --ff-only" % self.tree,
                        "git --git-dir=%s/.git --work-tree=%s pull" % (self.tree, self.tree)):
            self.assertDenied(command, who=("run",))
            (_, _), (dcode, dmsg) = self.both(command)
            self.assertEqual(dcode, 0, ("desk", command, dmsg))
        self.assertDenied("git pull", cwd=str(self.tmp / "tooling"), who=("run",))
        (_, _), (dcode, dmsg) = self.both("git pull", cwd=str(self.tmp / "tooling"))
        self.assertEqual(dcode, 0, ("desk", "git pull", dmsg))

    def test_a_desk_pull_in_a_live_runs_worktree_is_still_denied(self):
        # A run whose worktree holds the tooling root: the tree the pull acts on is the run's.
        self.a_run(item=94999, session="sess-9", worktree=str(self.tmp / "tooling"))
        for command in ("git -C %s pull" % self.tree, "git -C %s pull --ff-only" % self.tree):
            (_, _), (dcode, dmsg) = self.both(command)
            self.assertEqual(dcode, 2, ("desk", command, dmsg))
        # The push beside it is still the desk's.
        (_, _), (dcode, dmsg) = self.both("git -C %s push origin HEAD" % self.tree)
        self.assertEqual(dcode, 0, ("desk", "push", dmsg))

    def test_a_forced_checkout_and_a_clean_rewrite_the_tree_too(self):
        for command in ("git -C %s checkout -f" % self.tree, "git -C %s checkout --force" % self.tree,
                        "git -C %s clean -fd" % self.tree, "git -C %s clean -fdx" % self.tree,
                        "rsync -a %s/ %s/work/" % (self.S, self.tree),
                        "Expand-Archive -Path %s/p.zip -DestinationPath %s/work" % (self.S, self.tree)):
            self.assertDenied(command)
        for command in ("git -C %s clean -n" % self.tree, "git -C %s clean -nd" % self.tree,
                        "git -C %s checkout -b ab/1-x" % self.tree):
            self.assertAllowed(command)

    def test_the_word_patch_inside_a_quoted_argument_is_prose(self):
        # A real lifecycle call ends with report-outcome --note "run_record patch in scratchpad";
        # the patch tree rule counts a patch that is the command, not one inside a string.
        self.assertAllowed('echo "a run_record patch in scratchpad for Jon to apply"',
                           cwd=str(self.tmp / "tooling"))
        self.assertAllowed('echo report-outcome --note "patch in scratchpad"',
                           cwd=str(self.tmp / "tooling"))

    def test_reads_and_a_tree_without_tooling_are_untouched(self):
        for command in ("git -C %s log -3" % self.tree, "git -C %s status" % self.tree,
                        "git -C %s diff" % self.tree, "git -C %s pull" % fwd(self.other),
                        "git -C %s stash" % fwd(self.other),
                        "git -C %s checkout -b ab/1-x" % fwd(self.other),
                        "patch -d %s -p1 -i %s/p.patch" % (fwd(self.other), self.S)):
            self.assertAllowed(command)
