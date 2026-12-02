"""Started as a child by test_real_paths_wired. Prints whether the real paths guard is on."""

import sys

state = getattr(sys, "_jebskills_real_paths_guard", None)
print(bool(state and state["installed"]))
