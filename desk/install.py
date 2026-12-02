r"""Link Jon's skills directory at the desk, so /desk resolves to this repository.

Mirrors _Tooling/work/install/install_hooks.py in style, and touches exactly one path.
The desk needs no hook: a station talks to it by session message, so this script
writes no settings.json entry and touches nothing but the one link.

The link is a junction rather than a true symbolic link, which is what the /work
skill's own link already is: measured 2026-09-10, Get-Item reports LinkType
Junction on C:\Users\jon.eberly\.claude\skills\work. That is not a style
preference. A directory symbolic link needs either Developer Mode or an elevated
process, and on this machine neither holds, so os.symlink fails with WinError 1314,
"A required privilege is not held by the client". A junction to a local volume
needs no privilege at all, so Jon can run this himself from an ordinary terminal.
Both kinds read the same way to Python and to the skill loader.

It refuses rather than overwrites. Anything already sitting at the link path that
is not already a junction to this repository is left exactly as it is and
reported, because the alternative is a script that can delete a real directory of
somebody's work on the strength of a name collision.

The source path is the main checkout rather than any worktree on purpose. A
worktree comes and goes with the branch it was cut for, and a skill that
disappears when a branch is finished is worse than one that has to wait for a
merge.
"""

import os
import subprocess
from pathlib import Path

SOURCE = Path(r"C:\Git\PowerBI\_Tooling\desk")
LINK = Path(r"C:\Users\jon.eberly\.claude\skills\desk")
# The /desk-board command is a second skill in its own folder beside the desk, so it lands
# with the board on a merge, and it is linked the same way.
BOARD_SOURCE = SOURCE / "desk-board"
BOARD_LINK = Path(r"C:\Users\jon.eberly\.claude\skills\desk-board")


def link_target(path):
    """The directory a junction or a symbolic link at `path` points at, or None.

    os.readlink reads both kinds on Windows and raises OSError on anything that is
    not a reparse point, which is the cheapest way to tell a link apart from a real
    directory without reaching for anything Windows specific. A junction reads back
    in the extended length form, so that prefix comes off before any comparison.
    """
    try:
        raw = os.readlink(str(path))
    except OSError:
        return None
    if raw.startswith("\\\\?\\"):
        raw = raw[4:]
    return Path(raw)


def _same(a, b):
    return (os.path.normcase(os.path.abspath(str(a)))
            == os.path.normcase(os.path.abspath(str(b))))


def make_junction(source, link):
    """Create the junction, or raise SystemExit carrying what mklink said.

    mklink is a cmd builtin rather than an executable, hence the cmd /c. Reading
    its return code matters: a junction whose creation failed still leaves the
    caller with a path that does not exist, and a silent failure here would be
    reported by main as a successful install.
    """
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(source)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise SystemExit("mklink failed for %s: %s" % (link, detail))


def install(source=SOURCE, link=LINK):
    """Put a junction at `link` pointing at `source`, or refuse and say why.

    Returns "created" or "already linked". Every refusal raises SystemExit, so a
    caller cannot mistake one for a success, and nothing at the link path is
    removed, renamed or written through on any path out of here.

    The link check runs before the existence check because a junction pointing at a
    target that is no longer there is still a junction: os.path.lexists sees it but
    Path.is_dir does not, and calling that a stray file would be wrong.
    """
    if not Path(source).is_dir():
        raise SystemExit("refusing: the skill source %s is not a directory" % source)

    link = Path(link)
    existing = link_target(link)
    if existing is not None:
        if _same(existing, source):
            return "already linked"
        raise SystemExit(
            "refusing: %s is already a link to %s. Remove it by hand if that is "
            "stale, then run this again." % (link, existing))

    if os.path.lexists(str(link)):
        kind = "a directory" if link.is_dir() else "a file"
        raise SystemExit(
            "refusing: %s already exists and is %s, not a link. Move it out of the "
            "way by hand, then run this again." % (link, kind))

    link.parent.mkdir(parents=True, exist_ok=True)
    make_junction(source, link)
    return "created"


def main():
    for source, link in ((SOURCE, LINK), (BOARD_SOURCE, BOARD_LINK)):
        what = install(source, link)
        print("%s (%s)" % (link, what))
        print("points at %s" % link_target(link))


if __name__ == "__main__":
    main()
