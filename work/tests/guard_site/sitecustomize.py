"""Loaded by Python as a child process starts, when a test put this folder on PYTHONPATH.

An audit hook is not inherited, so a child a test starts would read the folders the fixture
names with nothing to stop it. This loads real_paths_guard from the folder above and puts
the same hook on the child. A failure here is left to show on the child's stderr, since a
child that ran unguarded without saying so would be worse.
"""

import importlib.util
import os
import sys


def _guard_this_process():
    here = os.path.dirname(os.path.abspath(__file__))
    source = os.path.join(os.path.dirname(here), "real_paths_guard.py")
    spec = importlib.util.spec_from_file_location("jebskills_real_paths_guard", source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.install(role="child")


_guard_this_process()
