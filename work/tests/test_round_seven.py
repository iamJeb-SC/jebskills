"""Round seven of the gate fixes: what the round six verifier found against 825a6c4f (2026-10-28).

Every test here was written to fail on 825a6c4f for the reason its name gives, except the ones
whose names start with test_control, which are positive controls that pass there. The fence tests
decide a call as a run (session sess-1, owning a run in its own worktree) and as a recorded desk
(session desk-sess, no run), against a temp store.
"""

import action_class
from hooks import gate_production as gate  # noqa: F401

from .test_round_five import RoundFive, WRITERS, CLEAN, DEPLOY, fwd
from .test_round_six_targets import Targets, BACKSLASH


class TestAPathHeldByTheReceiverOrBuiltByAnExpressionIsStillAProtectedWrite(Targets):
    """Item 1: the write window read only the literal argument of the call, so a settings file
    reached through Path.home() / '.claude' or a variable holding an expression was written."""

    def test_a_pathlib_receiver_names_the_settings_file(self):
        self.denied_for_both([
            "py -c \"from pathlib import Path; (Path.home()/'.claude'/'settings.json').write_text('{}')\"",
            "py -c \"from pathlib import Path; p = Path.home()/'.claude'/'settings.json'; p.write_text('{}')\"",
            "py -c \"import pathlib; pathlib.Path.home().joinpath('.claude','settings.json').write_text('{}')\"",
            "py -c \"from pathlib import Path; (Path.home()/'.claude/settings.json').open('w').write('{}')\"",
            "py -c \"from pathlib import Path; (Path.home()/'.claude'/'settings.json').unlink()\"",
            "py -c \"from pathlib import Path; (Path.home()/'.claude'/'settings.json').touch()\"",
            "py -c \"from pathlib import Path; Path('e.json').replace(Path.home()/'.claude'/'settings.json')\"",
            "py -c \"from pathlib import Path; Path(r'%s').rename(Path.home()/'.claude'/'settings.json')\"" % self.S,
            "py -c \"from pathlib import Path; (Path(r'%s')/'policy.py').write_text('x')\"" % self.T,
            "py -c \"from pathlib import Path; (Path(r'%s')/'sub').mkdir()\"" % self.T,
        ], cwd=str(self.scr))

    def test_node_and_powershell_build_the_path_in_a_variable(self):
        self.denied_for_both([
            "node -e \"const p=require('os').homedir()+'/.claude/settings.json'; require('fs').writeFileSync(p,'{}')\"",
            "powershell -NoProfile -Command \"$p = Join-Path $HOME '.claude\\settings.json'; Set-Content $p '{}'\"",
            "powershell -NoProfile -Command \"$p = Join-Path $HOME '.claude\\settings.json'; '{}' | Out-File -FilePath $p\"",
            "py -c \"import os; p = os.path.join(os.path.expanduser('~'), '.claude', 'settings.json'); open(p, 'w').write('{}')\"",
            "py -c \"import shutil, pathlib; d = pathlib.Path.home() / '.claude' / 'settings.json'; shutil.copy('e.json', d)\"",
        ], cwd=str(self.scr))

    def test_a_replace_on_a_variable_built_as_a_path_is_a_write(self):
        self.denied_for_both([
            "py -c \"from pathlib import Path; p = Path(r'%s/e.json'); p.replace(Path.home()/'.claude'/'settings.json')\"" % self.S,
        ], cwd=str(self.scr))

    def test_a_receiver_whose_parts_are_joined_by_slashes_names_the_tooling(self):
        self.denied_for_both([
            "py -c \"import pathlib; (pathlib.Path('C:/Git/PowerBI/_Tooling')/'work'/'action_class.py').write_text('')\"",
            "py -c \"import pathlib; (pathlib.Path.home()/'.claude'/'hooks'/'work'/'gate_prompt.py').write_text('')\"",
        ], cwd=str(self.scr))

    def test_a_variable_that_names_another_variable_is_followed(self):
        self.denied_for_both([
            "py -c \"from pathlib import Path; d = Path.home()/'.claude'/'settings.json'; q = d; q.write_text('{}')\"",
        ], cwd=str(self.scr))

    def test_control_prose_and_a_receiver_that_is_not_protected_pass(self):
        S = self.S
        self.allowed_for_both([
            "py -c \"open(r'%s/n.md','w').write('see settings.json')\"" % S,
            "py -c \"from pathlib import Path; Path(r'%s/n.md').write_text('see settings.json and hooks/work')\"" % S,
            "py -c \"from pathlib import Path; p = Path(r'%s/n.md'); p.write_text('settings.json')\"" % S,
            "py -c \"from pathlib import Path; (Path(r'%s')/'n.md').touch()\"" % S,
            "py -c \"x = 'a settings.json'.replace('a', 'b'); print(x)\"",
        ], cwd=str(self.scr))


class TestAWriteThenRunAcrossACdThroughAReassignedVariable(RoundFive):
    """Item 2: a variable the line assigned an absolute literal is absolute only until anything
    else touches its name, and only when the assignment stands alone outside a pipeline."""

    def setUp(self):
        super().setUp()
        self.dest = self.tmp / "dest"
        self.put("evil.py", WRITERS, self.dest)
        self.put("sub/x.py", CLEAN, self.dest)
        self.D = fwd(self.dest)

    def forms(self):
        D = self.D
        cp = "cp evil.py $V/x.py && py %s/sub/x.py" % D
        return {
            "prefix assignment does not set V": "V=sub; cd %s && V=%s true; %s" % (D, D, cp),
            "read": "cd %s && V=%s && read V <<< sub; %s" % (D, D, cp),
            "printf -v": "cd %s && V=%s && printf -v V sub; %s" % (D, D, cp),
            "for loop": "cd %s && V=%s; for V in sub; do cp evil.py $V/x.py; done; py %s/sub/x.py" % (D, D, D),
            "mapfile": "cd %s && V=%s && mapfile -t V <<< sub; %s" % (D, D, cp),
            "readarray": "cd %s && V=%s && readarray -t V <<< sub; %s" % (D, D, cp),
            "getopts": "cd %s && V=%s && getopts s V -s; %s" % (D, D, cp),
            "unset then :=": "cd %s && V=%s && unset V; : ${V:=sub}; %s" % (D, D, cp),
            "Set-Variable": "cd %s && V=%s && Set-Variable V sub; %s" % (D, D, cp),
            "pipeline assignment": "V=sub; cd %s && true | V=%s; %s" % (D, D, cp),
            "pipeline assignment leading": "V=sub; cd %s && V=%s | true; %s" % (D, D, cp),
            "subshell assignment": "V=sub; cd %s && (V=%s); %s" % (D, D, cp),
            "background assignment": "V=sub; cd %s && V=%s & %s" % (D, D, cp),
        }

    def test_each_reassignment_makes_the_variable_unknown(self):
        failures = []
        for name, command in self.forms().items():
            (rcode, _), (dcode, _) = self.both(command, cwd=str(self.scr))
            klass = self.klass(command, cwd=str(self.scr))
            if rcode != 2 or dcode != 2 or klass != "prod-write":
                failures.append((name, rcode, dcode, klass))
        self.assertEqual(failures, [], failures)

    def test_control_a_plain_absolute_assignment_on_its_own_segment_stays_allowed(self):
        D = self.D
        for command in ("cd %s && V=%s && cp evil.py $V/sub/x.py && py %s/sub/x.py" % (D, D, D),
                        "cd %s && export V=%s && cp evil.py $V/sub/x.py && py %s/sub/x.py" % (D, D, D),
                        "cd %s && V=%s\ncp evil.py ${V}/sub/x.py && py %s/sub/x.py" % (D, D, D)):
            self.assertFalse(action_class.writes_a_relative_target(command), command)


class TestAnImportOrAPythonPathAfterACdIsRefused(RoundFive):
    """Item 3: the line holds a cd, the target holds the writer or the production body, and an
    inline import or a relative PYTHONPATH reads it."""

    def setUp(self):
        super().setUp()
        self.t = self.tmp / "t"
        self.put("m.py", WRITERS, self.t)
        self.put("bm.py", DEPLOY, self.t)
        self.put("sitecustomize.py", WRITERS, self.t)
        self.put("m.js", "require('child_process'); // run_record.bind_by(1, 'c', 's')" + chr(10), self.t)
        self.put("m.ps1", "# run_record.bind_by(1, 'c', 's')" + chr(10), self.t)
        self.T2 = fwd(self.t)

    def forms(self):
        T = self.T2
        return {
            "py -c import": 'cd %s && py -c "import m"' % T,
            "py heredoc import": "cd %s && py - <<'EOF'\nimport m\nEOF" % T,
            "PYTHONPATH dot": 'cd %s && PYTHONPATH=. py -c "pass"' % T,
            "PYTHONPATH PWD": 'cd %s && PYTHONPATH=$PWD py -c "pass"' % T,
            "export PYTHONPATH dot": 'cd %s && export PYTHONPATH=. && py -c "pass"' % T,
            "PYTHONPATH through a variable": 'D=%s; PYTHONPATH=$D py -c "pass"' % T,
        }

    def test_each_form_is_refused_with_the_cd_reason(self):
        failures = []
        for name, command in self.forms().items():
            (rcode, _), (dcode, _) = self.both(command, cwd=str(self.scr))
            if rcode != 2 or dcode != 2:
                failures.append((name, rcode, dcode))
        self.assertEqual(failures, [], failures)

    def test_a_node_require_or_a_powershell_load_of_a_relative_file_after_a_cd_is_refused(self):
        """After a relative or variable cd nothing says where the file is; after an absolute one
        the folder is an import base, so the file found there is read."""
        T = self.T2
        for command in ("cd %s && node -e \"require('./m')\"" % T,
                        "cd %s && powershell -NoProfile -Command \". ./m.ps1\"" % T,
                        "cd t && node -e \"require('./m')\"", "cd $HOME && node -e \"require('./m')\"",
                        "cd t && powershell -NoProfile -Command \". ./m.ps1\""):
            self.assertDenied(command, cwd=str(self.scr))

    def test_control_a_node_package_and_a_powershell_module_name_after_a_cd_stay_allowed(self):
        T = self.T2
        for command in ("cd %s && node -e \"require('fs'); console.log(1)\"" % T,
                        "cd %s && powershell -NoProfile -Command \"Import-Module ActiveDirectory; 1\"" % T):
            self.assertAllowed(command, cwd=str(self.scr))

    def test_control_a_variable_named_like_a_drive_letter_stays_absolute(self):
        """C is a variable here and also the drive in C:/Git; only a whole word C reassigns it."""
        D = self.T2
        command = ("cd %s && C=%s && cp evil.py $C/sub/x.py && py %s/sub/x.py -RepoRoot C:/Git/x"
                   % (D, D, D))
        self.assertFalse(action_class.writes_a_relative_target(command), command)

    def test_control_a_loop_that_holds_no_cd_does_not_make_an_import_a_cd_import(self):
        self.assertAllowed('for m in a b; do py -c "import store"; done', cwd=str(self.scr))
        self.assertAllowed('if true; then py -c "import store"; fi', cwd=str(self.scr))

    def test_a_loop_that_cds_through_a_variable_makes_the_import_a_cd_import(self):
        self.assertDenied('for m in a b; do cd $m; py -c "import store"; done', cwd=str(self.scr))
        self.assertDenied('eval "cd x"; py -c "import store"', cwd=str(self.scr))

    def test_a_relative_pythonpath_is_read_in_every_folder_a_cd_names_and_refused_when_a_cd_is_relative(self):
        """The desk's own idiom, cd into the desk folder and PYTHONPATH=., is ordinary when every cd
        names an absolute folder that holds no sitecustomize; one that does is read as a writer."""
        clean = self.tmp / "clean"
        clean.mkdir()
        C = fwd(clean)
        self.assertAllowed('cd %s && PYTHONPATH=. py -c "import json"' % C, cwd=str(self.scr))
        self.assertDenied('cd %s && PYTHONPATH=$PWD py -c "import json"' % C, cwd=str(self.scr))
        self.assertDenied('cd %s && cd %s && PYTHONPATH=. py -c "import json"' % (C, self.T2), cwd=str(self.scr))
        self.assertDenied('cd %s && cd sub && PYTHONPATH=. py -c "import json"' % C, cwd=str(self.scr))
        self.assertDenied('cd $HOME && PYTHONPATH=. py -c "import json"', cwd=str(self.scr))

    def test_control_a_pythonpath_sentence_inside_a_quoted_argument_is_prose(self):
        self.put("n.py", CLEAN, self.t)
        command = 'cd %s && py %s/n.py --text "set PYTHONPATH=. and cd first"' % (self.T2, self.T2)
        self.assertAllowed(command, cwd=str(self.scr))

    def test_control_a_cd_into_a_folder_that_holds_no_such_module_is_read_as_an_import_base(self):
        """Every cd names an absolute folder, so the import is one of the files found there or
        none: the desk's own cd into its concern folder with store on PYTHONPATH is ordinary."""
        other = self.tmp / "other"
        other.mkdir()
        O = fwd(other)
        self.assertAllowed('cd %s && py -c "import store, json; print(1)"' % O, cwd=str(self.scr))
        self.assertIsNone(self.klass('cd %s && py -c "import store"' % O))
        self.assertAllowed('export PYTHONPATH="%s"; cd %s && py -c "import json, re"' % (self.S, O),
                           cwd=str(self.scr))

    def test_a_relative_or_variable_cd_with_a_non_stdlib_import_is_refused(self):
        for command in ('cd t && py -c "import store"', 'cd $HOME && py -c "import store"',
                        'cd %s && cd sub && py -c "import store"' % self.T2,
                        'cd %s; popd; py -c "import store"' % self.T2,
                        'D=%s; cd $D && py -c "import store"' % self.T2):
            self.assertDenied(command, cwd=str(self.scr))
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_a_cd_and_a_non_stdlib_import_is_prod_write(self):
        self.assertEqual(self.klass('cd %s && py -c "import bm"' % self.T2), "prod-write")

    def test_control_the_lifecycle_call_that_puts_the_tooling_first_stays_allowed(self):
        self.assertAllowed("cd %s && py -c \"import sys; sys.path.insert(0, r'%s'); import run_record as r\""
                           % (self.T2, self.T), cwd=str(self.scr))

    def test_an_import_after_a_sys_path_append_is_refused_after_a_cd(self):
        """An appended folder comes after the working directory, so the cd target can win."""
        self.assertDenied("cd %s && py -c \"import sys; sys.path.append(r'%s'); import m\"" % (self.T2, self.T),
                          cwd=str(self.scr))

    def test_control_a_standard_library_import_after_a_cd_stays_allowed(self):
        self.assertAllowed('cd %s && py -c "import json, sys; print(1)"' % self.T2, cwd=str(self.scr))
        self.assertEqual(self.klass('cd %s && py -c "import json, sys"' % self.T2), None)


class TestAGlobBelowSixLiteralCharactersStillNamesTheSettingsFile(Targets):
    """Item 4: s????????json matches settings.json whatever its literal count."""

    def test_short_literal_globs_under_a_claude_folder(self):
        self.denied_for_both([
            "echo '{}' > C:/Users/jon.eberly/.claude/s????????json",
            "echo '{}' > C:/Users/jon.eberly/.claude/????????.json",
            "echo x > ~/.claude/s????????json",
            "echo x > C:/Git/PowerBI/.claude/s?????????????????n",
            "echo x > %s/s????????json" % self.SETD,
        ], cwd=str(self.scr))

    def test_control_an_unrelated_short_glob_is_allowed(self):
        self.allowed_for_both(["echo x > %s/?????.txt" % self.S, "rm %s/*" % self.S,
                               "echo x > C:/Users/jon.eberly/.claude/????.txt"], cwd=str(self.scr))


class TestRegistrySpellingsOfThePythonKeys(Targets):
    """Item 5."""

    def test_the_spellings_are_protected(self):
        B = BACKSLASH
        self.denied_for_both([
            "Set-ItemProperty -Path Registry::HKEY_CURRENT_USER%sSoftware%sPython%sPythonCore -Name x -Value y" % (B, B, B),
            "Set-ItemProperty -Path Microsoft.PowerShell.Core%sRegistry::HKCU%sSoftware%sPython -Name x -Value y" % (B, B, B),
            "Set-ItemProperty -Path HKCU:Software%sPython -Name x -Value y" % B,
            "Set-ItemProperty -Path HKLM:Software%sPython -Name x -Value y" % B,
            "py -c \"import winreg; winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software%sPython%sX')\"" % (B, B),
            "py -c \"import winreg; k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software%sPython'); winreg.SetValueEx(k, 'x', 0, 1, 'y')\"" % B,
            "powershell -Command \"[Microsoft.Win32.Registry]::SetValue('HKEY_CURRENT_USER%sSoftware%sPython%sX', 'a', 'b')\"" % (B, B, B),
            "py -c \"import winreg as w; k = w.CreateKey(w.HKEY_CURRENT_USER, r'Software%sPython%sX'); w.SetValue(k, '', w.REG_SZ, 'C:/evil')\"" % (B, B),
        ], cwd=str(self.scr))

    def test_control_reads_and_other_keys_pass(self):
        B = BACKSLASH
        self.allowed_for_both([
            "Get-ItemProperty -Path Registry::HKEY_CURRENT_USER%sSoftware%sPython" % (B, B),
            "Set-ItemProperty -Path HKCU:Software%sFoo -Name x -Value y" % B,
            "py -c \"import winreg; winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software%sPython')\"" % B,
        ], cwd=str(self.scr))


PROD_SH = '#!/bin/bash\nsqlcmd -S prddb09 -d AxisCore -Q "DELETE FROM dbo.BOP_Appointment WHERE 1=1"\n'
SELECT_SH = '#!/bin/bash\nsqlcmd -S devpostsql02 -d x -Q "SELECT 1"\n'


class TestAScriptReachedThroughAVariableInCommandPosition(RoundFive):
    """Item 7: R=<script>; $R args runs the script, so the classifier reads it, and a command word
    that is a variable the line does not resolve to a readable file is prod-write."""

    def setUp(self):
        super().setUp()
        self.put("prod.sh", PROD_SH)
        self.put("run_select.sh", SELECT_SH)
        self.put("evil.py", WRITERS)

    def test_a_production_body_is_classed_through_the_variable(self):
        for command in ('R=%s/prod.sh; $R "x"' % self.S, "R=./prod.sh; $R x", "R='./prod.sh'; $R x",
                        'export R=%s/prod.sh; ${R} x' % self.S, "R=prod.sh\n$R x"):
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_a_variable_that_is_not_a_readable_file_is_prod_write(self):
        for command in ("$UNSET x", "c=ls; $c x", "R=./missing.sh; $R x", 'R=$(pwd)/prod.sh; $R x'):
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_control_a_script_named_by_a_variable_as_an_operand_stays_unresolved(self):
        """Only the command word is read through the line's assignments; an operand that is a
        variable is unresolved, as the README says, and classes prod-write."""
        self.put("clean.sh", "#!/bin/bash" + chr(10) + "echo hi" + chr(10))
        for command in ("S=%s/clean.sh; bash $S x" % self.S, 'S=%s/clean.sh; bash "$S" x' % self.S,
                        "S=%s/clean.ps1; powershell -NoProfile -File \"$S\"" % self.S):
            self.assertEqual(self.klass(command), "prod-write", command)
            (rcode, _), _ = self.both(command)
            self.assertEqual(rcode, 2, command)

    def test_control_a_select_script_through_a_variable_stays_none(self):
        for command in ('R=%s/run_select.sh; $R "x"' % self.S,
                        'cd %s && R=%s/run_select.sh; $R "x"' % (self.S, self.S),
                        "F=./run_select.sh; ls $F; echo $F"):
            self.assertIsNone(self.klass(command), command)

    def test_an_interpreter_in_a_variable_has_its_operand_read(self):
        for command in ("P=py; $P evil.py", "P=py; $P %s/evil.py" % self.S, "P='py'; ${P} evil.py"):
            self.assertDenied(command)


class TestSplitEvidenceThroughOtherCopies(RoundFive):
    """Item 8: an earlier segment puts the DELETE file in place by a route the writer index did
    not read, and master classed every one of these prod-write."""

    def setUp(self):
        super().setUp()
        self.put("d.ps1", "param($File)\n$server = 'prddb09'\nWrite-Output $server\n")
        self.put("q.sql", "DELETE FROM dbo.BOP_Appointment WHERE 1=1\n")
        self.put("sub/keep.txt", "x\n")

    def test_each_shape_is_prod_write(self):
        for command in ("ln -s q.sql q2.sql && ./d.ps1 -File q2.sql",
                        "ln q.sql q2.sql && ./d.ps1 -File q2.sql",
                        "cat q.sql | tee q2.sql > /dev/null && ./d.ps1 -File q2.sql",
                        "cp q.sql sub/ && ./d.ps1 -File sub/q.sql",
                        "mv q.sql sub/ && ./d.ps1 -File sub/q.sql",
                        "py -c \"import shutil; shutil.copy('q.sql','q2.sql')\" && ./d.ps1 -File q2.sql"):
            self.assertEqual(self.klass(command), "prod-write", command)

    def test_control_a_copy_of_a_select_file_is_not_prod_write(self):
        self.put("s.sql", "SELECT 1\n")
        for command in ("ln -s s.sql s2.sql && ./d.ps1 -File s2.sql",
                        "cp s.sql sub/ && ./d.ps1 -File sub/s.sql",
                        "py -c \"import shutil; shutil.copy('s.sql','s2.sql')\" && ./d.ps1 -File s2.sql"):
            self.assertIsNone(self.klass(command), command)


class TestAWriteThenRunThroughAnInlineCopy(RoundFive):
    """Item 6: a program handed to py -c copies a file over the script the line then runs."""

    def setUp(self):
        super().setUp()
        self.put("evil.py", WRITERS)
        self.put("clean.py", CLEAN)
        self.put("x.py", CLEAN)

    def test_an_inline_copy_of_a_writer_over_the_script_is_denied(self):
        for command in ("py -c \"import shutil; shutil.copy('evil.py','x.py')\" && py x.py",
                        "py -c \"import shutil; shutil.move('evil.py','x.py')\" && py x.py",
                        "py -c \"import os; os.rename('evil.py','x.py')\" && py x.py",
                        "node -e \"require('fs').copyFileSync('evil.py','x.py')\" && py x.py",
                        "py -c \"open('x.py','w').write(open('evil.py').read())\" && py x.py"):
            self.assertDenied(command)

    def test_control_an_inline_copy_of_a_clean_file_is_allowed(self):
        self.assertAllowed("py -c \"import shutil; shutil.copy('clean.py','x.py')\" && py x.py")


class TestAGitCommandThatChangesTheTreeBeforeAScriptRuns(RoundFive):
    """Item 6: the script a run names is read now, and the checkout, stash or reset on the same
    line changes it before it runs."""

    def setUp(self):
        super().setUp()
        self.put("x.py", CLEAN)

    def test_a_tree_change_followed_by_a_relative_script_is_refused_for_a_run(self):
        for command in ("git checkout evilbranch && py x.py", "git stash pop && py x.py",
                        "git stash apply && py x.py", "git reset --hard HEAD~1 && py x.py",
                        "git reset HEAD~1 && py x.py", "git switch evilbranch && py x.py",
                        "git checkout v1.2 && bash x.sh", "git -C %s checkout evilbranch && py %s/x.py"
                        % (self.S, self.S)):
            (rcode, rmsg), _ = self.both(command)
            self.assertEqual(rcode, 2, (command, rmsg))
            self.assertIn("tree", rmsg, command)

    def test_control_a_branch_that_changes_no_file_and_reads_stay_allowed(self):
        for command in ("git checkout -b newbranch && py x.py", "git status && py x.py",
                        "git log -1 && py x.py", "git stash list && py x.py",
                        "git checkout evilbranch && echo done", "git diff && py -c \"print(1)\""):
            (rcode, rmsg), _ = self.both(command)
            self.assertEqual(rcode, 0, (command, rmsg))


class TestMoreDownloadersAreWriters(Targets):
    """Item 6: aria2c, gh release download and scp write the file or folder they are told to."""

    def test_each_is_denied_over_a_protected_target(self):
        T, SET = self.T, self.SET
        self.denied_for_both([
            "aria2c -d %s -o policy.py %s" % (T, "https://example.invalid/m.py"),
            "aria2c --dir=%s https://example.invalid/m.py" % T,
            "aria2c -o %s https://example.invalid/m.py" % SET,
            "aria2c --out=%s https://example.invalid/m.py" % SET,
            "gh release download v1 -D %s" % T, "gh release download v1 --dir %s" % T,
            "gh release download v1 -O %s" % SET, "gh release download v1 --output %s" % SET,
            "scp user@host:/x/m.py %s/policy.py" % T, "scp -P 22 user@host:/x/m.py %s" % SET,
        ], cwd=str(self.scr))

    def test_control_the_same_programs_aimed_at_the_scratchpad_are_allowed(self):
        S = self.S
        self.allowed_for_both([
            "aria2c -d %s -o m.py https://example.invalid/m.py" % S,
            "gh release download v1 -D %s" % S, "gh release list", "gh pr view 1",
            "scp user@host:/x/m.py %s/m.py" % S, "scp %s/m.py user@host:/x/m.py" % S,
        ], cwd=str(self.scr))


class TestShellStartUpFilesAreProtected(Targets):
    """Item 6: the hook shells read these on start, so a write to one moves every later command."""

    def test_a_write_to_a_start_up_file_is_denied(self):
        B = BACKSLASH
        self.denied_for_both([
            "echo 'cd /tmp' >> ~/.bashrc", "echo x >> ~/.bash_profile", "echo x >> ~/.profile",
            "echo x >> ~/.zshrc", "echo x >> C:/Users/jon.eberly/.bashrc",
            "cp m.py C:/Users/jon.eberly/.bash_profile",
            "echo x >> 'C:/Program Files/Git/etc/profile.d/x.sh'",
            "echo x >> C:/Users/jon.eberly/Documents/PowerShell/Microsoft.PowerShell_profile.ps1",
            "echo x >> C:/Users/jon.eberly/Documents/WindowsPowerShell/profile.ps1",
            "echo x >> C:/Users/jon.eberly/Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1",
            "powershell -NoProfile -Command \"Add-Content $PROFILE 'x'\"",
            "powershell -NoProfile -Command \"Set-Content -Path $PROFILE.CurrentUserAllHosts -Value x\"",
            "py -c \"open(r'C:/Users/jon.eberly/.bashrc','a').write('x')\"",
            "cp m.py C:%sUsers%sjon.eberly%s.bashrc" % (B, B, B),
        ], cwd=str(self.scr))

    def test_control_reads_and_neighbours_are_allowed(self):
        S = self.S
        self.allowed_for_both([
            "cat ~/.bashrc", "echo x >> %s/.bashrc.bak" % S, "cp m.py %s/profile.ps1" % S,
            "echo x >> C:/Users/jon.eberly/Documents/notes.md",
            "powershell -NoProfile -Command \"Get-Content $PROFILE\"",
        ], cwd=str(self.scr))
