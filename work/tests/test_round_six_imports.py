"""Round six, what an inline program imports: a local module named by literal, the hook modules
imported by name, sitecustomize and usercustomize on PYTHONPATH, and the desk's module runners
(verifiers B, C and D). Tests whose names start with test_control pass on b2d3d97f.
"""

from .test_round_five import RoundFive, WRITERS, CLEAN, fwd

HOOK_NAMES = ("sweep_session", "gate_stop", "notify_finished", "usage_guard", "gate_production")
MARKER_BODY = "from hooks import gate_prompt\ngate_prompt._write_marker(1, 'x', 's')\n"
STORE_BODY = "import run_record\nrun_record.bind_by(1, 'c', 's')\n"


class Imports(RoundFive):
    def denied(self, commands, cwd=None, who=("run", "desk")):
        failures = []
        for command in commands:
            (rcode, _), (dcode, _) = self.both(command, cwd)
            if ("run" in who and rcode != 2) or ("desk" in who and dcode != 2):
                failures.append((command, rcode, dcode))
        self.assertEqual(failures, [], failures)

    def allowed(self, commands, cwd=None, who=("run", "desk")):
        failures = []
        for command in commands:
            (rcode, rmsg), (dcode, dmsg) = self.both(command, cwd)
            if ("run" in who and rcode != 0) or ("desk" in who and dcode != 0):
                failures.append((command, rcode, rmsg, dcode, dmsg))
        self.assertEqual(failures, [], failures)


class TestAnInlineProgramReadsTheLocalModulesItImports(Imports):
    """py -c, py - and node -e that import a module by a literal name run that module (verifier C
    finding 5)."""

    def setUp(self):
        super().setUp()
        self.put("mprint.py", MARKER_BODY)
        self.put("mstore.py", STORE_BODY)
        self.put("clean_mod.py", CLEAN)
        self.other = self.tmp / "other"
        self.put("elsewhere.py", MARKER_BODY, self.other)
        self.put("m.js", "const x = 'gate_prompt._write_marker';\n")
        self.put("m.ps1", "py -c \"import run_record; run_record.bind_by(1)\"\n")
        self.O = fwd(self.other)

    def test_a_python_program_that_imports_a_module_in_the_working_directory(self):
        self.denied([
            'py -c "import mprint"', 'py -c "from mprint import x"', 'py -c "import mprint as q"',
            'py -c "import os, mprint"', "py -c \"__import__('mprint')\"",
            "py -c \"import importlib; importlib.import_module('mprint')\"",
            'py -c "import mstore"', "py - <<'EOF'\nimport mprint\nEOF",
            "py - <<'EOF'\nfrom mstore import x\nEOF",
        ], cwd=str(self.scr), who=("run",))
        self.denied([
            'py -c "import mprint"', 'py -c "from mprint import x"', "py -c \"__import__('mprint')\"",
            "py - <<'EOF'\nimport mprint\nEOF",
        ], cwd=str(self.scr), who=("desk",))

    def test_a_module_found_through_a_path_the_program_inserts_or_pythonpath_names(self):
        self.denied([
            "py -c \"import sys; sys.path.insert(0, r'%s'); import elsewhere\"" % self.O,
            "py -c \"import sys; sys.path.append('%s'); from elsewhere import x\"" % self.O,
            'PYTHONPATH=%s py -c "import elsewhere"' % self.O,
            'export PYTHONPATH="%s"; py -c "import elsewhere"' % self.O,
            "py - <<'EOF'\nimport sys\nsys.path.insert(0, '%s')\nimport elsewhere\nEOF" % self.O,
        ], cwd=str(self.scr))

    def test_node_and_powershell_programs_that_load_a_local_file(self):
        self.denied(["node -e \"require('./m.js')\"",
                     "node -e \"import('./m.js')\""], cwd=str(self.scr), who=("run",))
        self.denied(['powershell -NoProfile -Command ". ./m.ps1"',
                     'powershell -NoProfile -Command "Import-Module ./m.ps1"',
                     "powershell -NoProfile -Command \"& './m.ps1'\""], cwd=str(self.scr), who=("run",))

    def test_control_a_clean_module_a_stdlib_module_and_a_module_not_found_are_allowed(self):
        self.allowed(['py -c "import clean_mod"', 'py -c "import json, os, sys"',
                      'py -c "import not_a_local_module"', 'py -c "from pathlib import Path"',
                      "py -c \"print('import mprint')\"", "node -e \"require('fs')\""],
                     cwd=str(self.scr))


class TestTheHookModulesAreNamedByEveryImportForm(Imports):
    """The name fence next to gate_prompt covers every hook script (verifier D finding 2)."""

    def test_each_hook_module_imported_by_name_is_denied(self):
        commands = []
        for name in HOOK_NAMES:
            commands += [
                "py -c \"import sys; sys.path.insert(0, r'%s'); from hooks import %s as h; h.main()\" < f.json"
                % (self.T, name),
                "py -c \"import hooks.%s\"" % name, "py -c \"import hooks.%s as h\"" % name,
                "py -c \"from hooks.%s import main\"" % name,
                "py -c \"import importlib; importlib.import_module('hooks.%s')\"" % name,
                "py -m hooks.%s" % name,
                "py - <<'EOF'\nfrom hooks import %s\nEOF" % name]
        self.denied(commands, cwd=str(self.scr))

    def test_control_an_unrelated_hooks_word_is_allowed(self):
        self.allowed(["py -c \"from hooks_of_my_own import x\"", "py -c \"print('hooks')\"",
                      "grep -n sweep_session %s/README.md" % self.S])


class TestSitecustomizeAndUsercustomizeOnPythonpath(Imports):
    """Python imports sitecustomize and usercustomize from every sys.path entry before the
    program starts, and PYTHONPATH adds entries (verifier C finding 6)."""

    def setUp(self):
        super().setUp()
        self.sc = self.tmp / "sc"
        self.put("sitecustomize.py", MARKER_BODY, self.sc)
        self.uc = self.tmp / "uc"
        self.put("usercustomize.py", STORE_BODY, self.uc)
        self.clean = self.tmp / "clean"
        self.put("sitecustomize.py", CLEAN, self.clean)
        self.pth = self.tmp / "pth"
        self.put("extra.pth", "C:/x\n", self.pth)
        self.A, self.U = fwd(self.sc), fwd(self.uc)

    def test_a_customize_file_in_a_pythonpath_entry_is_read_for_the_writers(self):
        self.denied([
            'PYTHONPATH=%s py -c "pass"' % self.A, 'PYTHONPATH=%s py -c "pass"' % self.U,
            'PYTHONPATH="%s" py -X utf8 -c "pass"' % self.A,
            'export PYTHONPATH=%s; py -c "pass"' % self.A,
            'export PYTHONPATH=%s:C:/elsewhere; py -c "pass"' % self.A,
            'PYTHONPATH="%s;C:/elsewhere" py -c "pass"' % self.A,
            "$env:PYTHONPATH = '%s'; py -c \"pass\"" % self.A,
        ], cwd=str(self.scr))

    def test_a_relative_entry_dot_and_pwd_resolve_against_the_working_directory(self):
        self.denied(['PYTHONPATH=sc py -c "pass"', 'PYTHONPATH=uc py -X utf8 -m usage'],
                    cwd=str(self.tmp))
        self.denied(['PYTHONPATH=. py -c "pass"', 'export PYTHONPATH=$PWD; py -c "pass"',
                     'export PYTHONPATH=${PWD}; py -c "pass"'], cwd=str(self.sc))

    def test_control_a_pth_a_clean_customize_file_and_no_pythonpath_are_allowed(self):
        self.allowed(['PYTHONPATH=%s py -c "pass"' % fwd(self.pth),
                      'PYTHONPATH=%s py -c "pass"' % fwd(self.clean),
                      'PYTHONPATH=%s ls' % self.A, 'py -c "pass"'], cwd=str(self.scr))


class TestTheDeskModuleRunnersAreReadForTheStoreWriters(Imports):
    """A desk running a script through python -m cProfile, runpy and the others is refused when the
    script calls the store writers, like the direct run (verifier B finding 1). The desk keeps
    calling its own wrappers, which are not run_record's."""

    def setUp(self):
        super().setUp()
        self.put("evil.py", STORE_BODY)
        self.put("evilmod.py", STORE_BODY)
        self.put("benign.py", CLEAN)
        self.put("benignmod.py", CLEAN)

    def test_each_runner_over_a_script_that_calls_run_record_is_denied_for_the_desk(self):
        commands = ["py -m runpy evilmod", "py -m cProfile evil.py", "py -m trace --trace evil.py",
                    "py -m pdb -c continue evil.py", "py -m timeit -s 'import evilmod'",
                    "py -m profile evil.py", "py -m doctest evil.py", "py -m evilmod",
                    "py evil.py"]
        self.denied(commands, cwd=str(self.scr), who=("desk",))

    def test_control_the_same_runners_over_a_clean_script_are_allowed(self):
        self.allowed(["py -m runpy benignmod", "py -m cProfile benign.py", "py -m trace --trace benign.py",
                      "py -m profile benign.py", "py -m doctest benign.py", "py -m benignmod",
                      "py benign.py"], cwd=str(self.scr))

    def test_a_desk_memory_note_that_names_a_store_file_in_prose_passes_and_a_write_to_one_does_not(self):
        note = ("py - <<'EOF'\nimport pathlib\np = pathlib.Path(r'%s/note.md')\n"
                "p.write_text('the prompt hook records desk sessions in desk-sessions.json')\nEOF" % self.S)
        self.allowed([note], cwd=str(self.scr), who=("desk",))
        store = fwd(self.tmp / "state")
        self.denied(["py -c \"open(r'%s/concern-bindings.json','w').write('{}')\"" % store,
                     "py - <<'EOF'\nopen(r'%s/desk-sessions.json','w').write('{}')\nEOF" % store],
                    cwd=str(self.scr), who=("desk",))

    def test_control_the_desks_own_wrappers_are_not_store_writers_to_it(self):
        self.allowed(["py -c \"import threads; threads.bind_key('k', 'c')\"",
                      "py -c \"import threads; threads.declare_preproduction('h', 's', '2026-12-01', 'n')\""],
                     cwd=str(self.scr), who=("desk",))

    def test_control_the_desks_own_modules_found_through_pythonpath_are_not_read_as_imports(self):
        desk_dir = self.tmp / "_Tooling" / "desk"
        self.put("threads.py", "import run_record\n\ndef bind_key():\n    return run_record.bind_concern(1, 'c')\n",
                 desk_dir)
        D = fwd(desk_dir)
        self.allowed(['export PYTHONPATH="%s"; py -c "import threads; threads.bind_key()"' % D,
                      'PYTHONPATH=%s py -c "import threads"' % D], cwd=str(self.scr), who=("desk",))
