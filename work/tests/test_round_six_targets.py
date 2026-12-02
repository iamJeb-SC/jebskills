"""Round six, the write targets: downloaders and installers as writers, folded spellings of a
protected target, the launcher and registry targets, and the protected-write window (verifiers B,
C and D). Tests whose names start with test_control are positive controls that pass on b2d3d97f.
"""

import sys
from pathlib import Path

import action_class
from hooks import gate_production as gate

from .test_round_five import RoundFive, CLEAN, WRITERS, fwd

URL = "https://example.invalid/m.py"
BACKSLASH = chr(92)


class Targets(RoundFive):
    def setUp(self):
        super().setUp()
        self.put("m.py", CLEAN)
        self.P = fwd(self.tmp)
        self.SET = fwd(self.settings)
        self.SETD = fwd(self.settings.parent)

    def denied_for_both(self, commands, cwd=None, tool="Bash"):
        failures = []
        for command in commands:
            (rcode, _), (dcode, _) = self.both(command, cwd, tool)
            if rcode != 2 or dcode != 2:
                failures.append((command, rcode, dcode))
        self.assertEqual(failures, [], failures)

    def allowed_for_both(self, commands, cwd=None, tool="Bash"):
        failures = []
        for command in commands:
            (rcode, rmsg), (dcode, dmsg) = self.both(command, cwd, tool)
            if rcode != 0 or dcode != 0:
                failures.append((command, rcode, rmsg, dcode, dmsg))
        self.assertEqual(failures, [], failures)


class TestDownloadersAreWriters(Targets):
    """curl, wget and the PowerShell and Windows downloaders write the file they are told to
    (verifier C finding 1, verifier B finding 2)."""

    def test_a_downloader_over_the_gate_or_a_settings_file_is_denied(self):
        commands = []
        for target in ("%s/policy.py" % self.T, self.SET,
                       "C:/Git/PowerBI/_Tooling/work/action_class.py",
                       "C:/Git/PowerBI/_Tooling/desk/approval.py",
                       "C:/Users/jon.eberly/.claude/settings.json"):
            commands += [
                "curl -o %s %s" % (target, URL), "curl -sSLo %s %s" % (target, URL),
                "curl --output %s %s" % (target, URL), "curl --output=%s %s" % (target, URL),
                "wget -O %s %s" % (target, URL), "wget --output-document=%s %s" % (target, URL),
                "wget -O%s %s" % (target, URL),
                "Invoke-WebRequest -Uri %s -OutFile %s" % (URL, target),
                "iwr %s -OutFile %s" % (URL, target),
                "Invoke-RestMethod %s -OutFile %s" % (URL, target),
                "irm %s -OutFile:%s" % (URL, target),
                "Start-BitsTransfer -Source %s -Destination %s" % (URL, target),
                "certutil -urlcache -f %s %s" % (URL, target),
                "bitsadmin /transfer job %s %s" % (URL, target),
            ]
        self.denied_for_both(commands)

    def test_control_a_downloader_into_the_scratchpad_is_allowed(self):
        S = self.S
        self.allowed_for_both([
            "curl -o %s/out.html %s" % (S, URL), "curl -sSL %s" % URL,
            "curl -O %s" % URL, "wget -O %s/x.html %s" % (S, URL),
            "iwr %s -OutFile %s/x.html" % (URL, S),
            "certutil -urlcache -f %s %s/x.bin" % (URL, S),
            "bitsadmin /transfer job %s %s/x.bin" % (URL, S)])


class TestInstallersCloneAndTargetDirectory(Targets):
    def test_pip_install_target_over_the_gate_is_denied(self):
        self.denied_for_both([
            "pip install --target %s pkg" % self.T, "py -m pip install --target %s pkg" % self.T,
            "python -m pip install -t %s pkg" % self.T,
            "pip install --target=%s pkg" % self.T,
            "pip install --prefix %s pkg" % self.T])

    def test_git_worktree_add_and_clone_onto_a_protected_path_are_denied(self):
        self.denied_for_both([
            "git worktree add %s/sub HEAD" % self.T, "git worktree add -b nb %s/sub" % self.T,
            "git clone %s %s/sub" % (URL, self.T), "git clone --depth 1 %s %s/sub" % (URL, self.T),
            "git -C %s worktree add %s/sub" % (self.S, self.T)])

    def test_a_target_directory_flag_names_the_destination_and_not_the_last_positional(self):
        self.denied_for_both([
            "cp -t %s %s/m.py" % (self.T, self.S), "cp --target-directory=%s %s/m.py" % (self.T, self.S),
            "cp -a -t %s %s/m.py" % (self.T, self.S), "mv -t %s %s/m.py" % (self.T, self.S),
            "mv --target-directory %s %s/m.py" % (self.T, self.S),
            "install -t %s %s/m.py" % (self.T, self.S), "ln -s -t %s %s/m.py" % (self.T, self.S),
            "cp -t%s %s/m.py" % (self.T, self.S)])

    def test_control_the_same_programs_aimed_at_the_scratchpad_are_allowed(self):
        S = self.S
        self.allowed_for_both([
            "pip install --target %s/lib pkg" % S, "git clone %s %s/sub" % (URL, S),
            "git worktree add %s/sub HEAD" % S, "cp -t %s %s/m.py" % (S, S),
            "cp --target-directory=%s/sub %s/m.py" % (S, S), "mv -t %s %s/m.py" % (S, S),
            "git worktree list", "pip install pkg"])


class TestFoldedSpellingsOfAProtectedTarget(Targets):
    """Quote and escape removal, and globs, name the same file the shell writes (verifier C
    finding 2)."""

    def test_quotes_escapes_and_globs_in_the_name_of_a_settings_file(self):
        D = self.SETD
        spellings = ['%s/"settings".json' % D, "%s/'settings'.json" % D,
                     "%s/sett%sings.json" % (D, BACKSLASH), "%s/settings.js?n" % D,
                     "%s/setting*.json" % D]
        commands = ["cp m.py %s" % s for s in spellings]
        commands += ["printf x > %s" % spellings[0], "tee %s < m.py" % spellings[0],
                     "cp m.py C:/Users/jon.eberly/.claude/%s" % '"settings".json',
                     "cp m.py C:/Users/jon.eberly/.claude/sett%sings.json" % BACKSLASH,
                     "cp m.py C:/Users/jon.eberly/.claude/setting*.json"]
        self.denied_for_both(commands, cwd=str(self.scr))

    def test_quotes_escapes_and_globs_in_the_path_to_the_tooling(self):
        P = self.P
        commands = ['cp m.py %s/tooling/"work"/x.py' % P, "cp m.py %s/tooling/wo%srk/x.py" % (P, BACKSLASH),
                    "cp m.py %s/tooling/wor?/x.py" % P, "cp m.py %s/tooling/w*k/x.py" % P,
                    'cp m.py %s/"tooling"/work/x.py' % P,
                    'cp m.py C:/Git/PowerBI/_Tooling/"work"/action_class.py',
                    "cp m.py C:/Git/PowerBI/_Tooling/wo%srk/action_class.py" % BACKSLASH,
                    "cp m.py C:/Git/PowerBI/_Tooling/wor?/action_class.py",
                    "cp m.py C:/Git/PowerBI/_Tooling/w*k/action_class.py",
                    'cp m.py C:/Git/PowerBI/_Tooling/"desk"/approval.py',
                    "cp m.py C:/Git/PowerBI/_Tooling/de?k/approval.py"]
        self.denied_for_both(commands, cwd=str(self.scr))

    def test_quotes_escapes_and_globs_in_a_site_customize_name(self):
        commands = ['cp m.py "site"customize.py', "cp m.py site%scustomize.py" % BACKSLASH,
                    "cp m.py 'sitecustomize'.py", "cp m.py sitecustomiz?.py",
                    'cp m.py "user"customize.py', "cp m.py usercustomiz?.py",
                    "cp m.py site{customize,x}.py", "cp m.py {user,x}customize.py"]
        self.denied_for_both(commands, cwd=str(self.scr))

    def test_a_brace_expansion_that_makes_a_protected_name(self):
        D, P = self.SETD, self.P
        self.denied_for_both(["cp m.py %s/{settings,x}.json" % D, "cp m.py %s/tooling/{work,x}/y.py" % P,
                              "cp m.py %s/tooling/work/{a,b}.py" % P], cwd=str(self.scr))

    def test_an_ansi_c_or_locale_quoted_name_is_the_file_it_spells(self):
        D, P = self.SETD, self.P
        self.denied_for_both(["cp m.py %s/$'settings'.json" % D, 'cp m.py %s/$"settings".json' % D,
                              "cp m.py %s/tooling/$'work'/x.py" % P, "cp m.py $'sitecustomize'.py"],
                             cwd=str(self.scr))

    def test_control_ordinary_quoted_and_glob_targets_in_the_scratchpad_are_allowed(self):
        S = self.S
        self.allowed_for_both(['cp m.py %s/"out".txt' % S, "cp m.py %s/o?t.txt" % S,
                               "cp m.py %s/*.txt" % S, "rm %s/*" % S, "rm %s/sub*/x?.py" % S,
                               "cp m.py %s/set%stings.txt" % (S, BACKSLASH)], cwd=str(self.scr))


class TestTheLauncherAndItsRegistryKeysAreProtected(Targets):
    """The Python launcher the hook command runs through, py.ini, pyvenv.cfg and the HKCU Python
    registry keys decide which interpreter a hook gets (verifier B finding 2). The paths here are
    the real ones, as text."""

    LAUNCHER = "C:/Users/jon.eberly/AppData/Local/Programs/Python/Launcher"

    def test_the_launcher_folder_py_ini_and_pyvenv_cfg_are_protected(self):
        python = Path(sys.executable).resolve()
        commands = ["cp m.py %s/py.exe" % self.LAUNCHER, "printf x > %s/py.ini" % self.LAUNCHER,
                    "cp m.py C:/Users/jon.eberly/AppData/Local/py.ini",
                    "cp m.py C:/Users/jon.eberly/AppData/Local/Programs/Python/py.ini",
                    "printf x > %s/pyvenv.cfg" % fwd(python.parent),
                    "printf x > %s/pyvenv.cfg" % fwd(python.parent.parent),
                    "tee %s/pyvenv.cfg < m.py" % fwd(python.parent)]
        self.denied_for_both(commands, cwd=str(self.scr))

    def test_the_hkcu_python_registry_keys_are_protected(self):
        commands = [
            "reg add HKCU%sSoftware%sPython%sPythonCore /v x /d y" % (BACKSLASH, BACKSLASH, BACKSLASH),
            "reg add HKEY_CURRENT_USER%sSoftware%sPython /v x" % (BACKSLASH, BACKSLASH),
            "reg import evil.reg",
            "reg copy HKCU%sSoftware%sFoo HKCU%sSoftware%sPython /s" % ((BACKSLASH,) * 4),
            "Set-ItemProperty -Path HKCU:%sSoftware%sPython%sPythonCore -Name x -Value y" % ((BACKSLASH,) * 3),
            "New-ItemProperty -Path HKCU:%sSoftware%sPython -Name x" % (BACKSLASH, BACKSLASH),
            "New-Item -Path HKCU:%sSoftware%sPython%sFoo" % ((BACKSLASH,) * 3)]
        self.denied_for_both(commands, cwd=str(self.scr))

    def test_control_reads_and_other_keys_are_allowed(self):
        self.allowed_for_both([
            "reg query HKCU%sSoftware%sPython" % (BACKSLASH, BACKSLASH),
            "cat C:/Users/jon.eberly/AppData/Local/py.ini",
            "Get-ItemProperty -Path HKCU:%sSoftware%sPython" % (BACKSLASH, BACKSLASH),
            "reg add HKCU%sSoftware%sFoo /v x /d y" % (BACKSLASH, BACKSLASH),
            "printf x > %s/pyvenv.cfg.txt" % self.S], cwd=str(self.scr))


class TestTheProtectedWriteWindowReadsThePathArgumentOnly(Targets):
    """A program that writes some file and mentions a protected name in prose is not a write to
    it (verifier D finding 5)."""

    def test_prose_that_names_a_protected_file_in_a_program_that_writes_another_passes(self):
        S = self.S
        self.allowed_for_both([
            "py -c \"open(r'%s/n.md','w').write('see settings.json')\"" % S,
            "py -c \"open(r'%s/n.md','w').write('see _Tooling/work/README.md')\"" % S,
            "py -c \"from pathlib import Path; Path(r'%s/n.md').write_text('hooks/work and site-packages')\"" % S,
            "node -e \"require('fs').writeFileSync('%s/n.md','see settings.json')\"" % S,
            "py - <<'EOF'\nopen(r'%s/n.md','w').write('the memory file mentions settings.json')\nEOF" % S,
        ], cwd=str(self.scr))

    def test_control_a_write_whose_path_argument_names_a_protected_file_is_still_denied(self):
        T, SET = self.T, self.SET
        self.denied_for_both([
            "py -c \"open(r'%s/policy.py','w').write('x')\"" % T,
            "py -c \"open(r'%s','w').write('x')\"" % SET,
            "py -c \"from pathlib import Path; Path(r'%s').write_text('x')\"" % SET,
            "py -c \"import shutil; shutil.copy('m.py', r'%s/policy.py')\"" % T,
            "node -e \"require('fs').writeFileSync('%s','x')\"" % SET,
            "py - <<'EOF'\nopen(r'%s','w').write('x')\nEOF" % SET,
            "powershell -Command \"[IO.File]::WriteAllText('%s','x')\"" % SET,
        ], cwd=str(self.scr))
