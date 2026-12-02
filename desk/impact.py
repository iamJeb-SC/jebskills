r"""Who reads this object, measured from the SQL catalog rather than eyeballed.

readers() fills the Impact column on the change table the desk prints at close. It runs
_SqlCatalog/_scripts/Find-ImpactedObjects.ps1 for one object against one target, with
-OutCsv into a temp directory, and reads the CSV. The script is offline: it was read in
full on 2026-09-09 and touches nothing but the catalog CSVs and definition files already
on disk, so nothing here reaches a server and nothing here issues SQL. It must stay that
way.

What a reader is. The closure the script emits is every SQL object that transitively
depends on the seed, which is a dependent and not a reader. A reader is a row with
IsReportFacing = 1, the script's own graded verdict that a Power BI query names the
object, either by the usp_PBI / vw_PBI name pattern or by appearing in captured report
query text. Measured 2026-09-09 on four objects: a purchase event table on the warehouse
returns 26 closure rows and 0 report-facing, a premium fact table there returns 97 and
26, an order number table on the main production server returns 9 and 3, and a member
policy table there returns 623 and 24. So counting the
CSV's rows, which is what the brief and the design paragraph both assume, would have
scored the purchase event table at 26 readers when its own worked example calls it zero, and
would have made every band a count of stored procedures rather than of report exposure.
ReportRefCount is how many captured report queries name that one object; it is not
summed here, because two reports naming one view and one report naming two views are
not the same exposure and the object count is the one the change table asks for.

The bands are a first cut rather than a measured threshold, carried over from the brief:
none at 0, LOW at 1 to 2, MEDIUM at 3 to 5, MAJOR at 6 or more. Against the four objects
above they place the order number table at MEDIUM and both the premium fact table and
the member policy table at
MAJOR, which is the right ordering, but nothing has yet calibrated where LOW should stop
against how much work a real change costs.

The two zeros, which are not the same answer. An empty closure means the dependency
graph found nothing at all downstream of the seed, and the script writes no CSV whatever
for it, so a missing file after a clean run is the ordinary shape of a real zero rather
than a fault. That reads none. A non-empty closure carrying no report-facing row is a
different claim: the graph found dependents and the query-text corpus was silent about
all of them. That corpus does not cover the estate. 159 of 409 non-personal datasets
return no query text on any route, recorded in the AB#92316 folder's Downstream Report
Inventory rather than in _SqlCatalog's own README, which the brief and DESIGN.md both
cite for it and which does not carry the figure. Unread is not no, so that zero reads
unmeasured. The design's worked example row calls the purchase event table "none, 0 readers";
on the real columns it is "unmeasured, 0 readers", and it is exactly the row the rule
exists to protect.

Which blind spots force unmeasured. The script always prints a blind spots block, and
two of its lines never discriminate between one run and another. The unresolved and
ambiguous edge counts are a property of the whole target: 154 and 1 on both warehouse
runs, 679 and 166 on both runs against the main production server. The dynamic-SQL
residual is not constant, since
it drops the objects whose definition text names the seed, and it measured 111 for
the member policy table against 153 for the order number table on the same day. It
still cannot set the flag, for the different reason that it is above zero on every run
of both targets, so honouring it would mark the whole estate unmeasured and the column
would stop distinguishing anything. Both are named here as standing limits and neither
is per-run evidence. The script has an object-specific version of the edge line, the
cross-database and linked-server edges leaving from INSIDE this closure, and that one is
honoured: it fired at 386 for the member policy table and did not fire for the other three, so
it separates a closure that really stops at a database boundary from one that does not.

The script's multi-schema note is the same shape and gets the same treatment. It prints
"3 object name(s) exist in more than one schema" on every warehouse run whatever the
seed, so the note itself is not evidence about this object. The seed-specific version is,
and it is checked here against the catalog rather than read off the console: the bare
name the closure actually walks on is looked up across objects, tables and dependency
edges, and a name carried by more than one schema sets the flag. The premium fact table
exists in two schemas on the warehouse, so it comes back dark for that reason with its
26 readers intact.

The remaining dark tests are the degraded text scan, a weak-evidence lead sitting in the
closure, a closure row the script could not grade at all, and the empty report-facing
verdict above.

A measured reader survives a dark run. dark rides in the returned dict beside the count
and does not suppress it, because every blind spot here is a place the closure could be
missing something. None of them can delete a reader that was found, so a count above
zero stands and only a zero is disarmed.

The schema is not honoured by the script and has to be honoured here. Line 74 of
Find-ImpactedObjects.ps1 splits a schema-qualified seed on the dot and keeps the last
part, so every seed is a bare name from there on and the closure is walked on an
adjacency keyed on bare names. Measured 2026-09-09: the premium fact table asked for
under a schema that does not exist returned a closure byte-identical to the real one's,
and the purchase event table asked for the same way returned a confident answer over
its real 26 objects. The CSV's Root column records the bare
name too, so nothing in the output shows the substitution happened. So a schema-qualified
name is checked against the target's own catalog before the script is run at all, and a
schema the catalog does not hold for that bare name is refused rather than quietly
answered as some other schema's object.

The standing limit worth saying plainly: nothing in _SqlCatalog links a closure to a
named dataset, so this module cannot tell which unread dataset a given zero is hiding
behind. It can only tell that the verdict came from the corpus, which is the line drawn
above. And a report whose M query reads the base table directly, naming no view or
procedure, is invisible to the dependency graph in both directions.

Nothing here writes anything the desk keeps. The only file created is one CSV in a
temp directory that is removed before the call returns, so there is no lock, no
atomicity and no scratch left behind. Every failure comes back as severity unmeasured
with a reason naming what happened, never as a silent zero, which is the rule store.py
and feeds.py already keep: a caller gets the answer or gets told it was not measured.
"""

import csv
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import desksite

# The checkout that holds the SQL catalog, and the offline script under it. Module level
# so a test can rebind any of them without a second knob. The checkout is catalog.repo in
# the site config. It used to be the checkout this package sits in, found by its .git
# marker, which was right only while the desk lived in the same repository as the catalog.
# A machine with no catalog has no catalog.repo, all three names are None, and readers()
# answers every lookup unmeasured with NO_CATALOG as its reason.
_CATALOG_REPO = desksite.siteconfig.get("catalog.repo")
REPO = Path(_CATALOG_REPO) if _CATALOG_REPO else None
SCRIPT = REPO / "_SqlCatalog" / "_scripts" / "Find-ImpactedObjects.ps1" if REPO else None

# The catalog itself, one directory per instance, read here only to answer which schemas
# carry a given bare name. Every file named is a local CSV; nothing in this module opens
# a connection.
CATALOG = REPO / "_SqlCatalog" if REPO else None

# What the Impact column says on a machine where no catalog is configured.
NO_CATALOG = "no catalog is configured on this machine"

# (file, schema column, name column) for each place a name can appear, matching the
# three-way existence test the script makes at its own line 151. A table seed appears in
# tables.csv, a module in objects.csv, and an entity that exists only as the far end of
# an edge in dependencies.csv.
CATALOG_SOURCES = (("objects.csv", "SchemaName", "ObjectName"),
                   ("tables.csv", "SchemaName", "ObjectName"),
                   ("dependencies.csv", "RefSchema", "RefEntity"))

# The script's own ValidateSet, which is catalog.targets in the site config. Checked here
# so an unknown target is named by us rather than arriving as a PowerShell parameter
# binding error with no object in it.
TARGETS = tuple(desksite.siteconfig.get("catalog.targets", []) or [])

# The target a caller who names none gets, catalog.default_target in the site config,
# which is where the change table's database rows have landed so far. A caller with a
# different target passes it; nothing guesses across every target, because five closures
# is five answers and the column holds one.
DEFAULT_TARGET = desksite.siteconfig.get("catalog.default_target")

# Lowest count in each band, highest band first. A first cut, per the docstring.
BANDS = ((6, "MAJOR"), (3, "MEDIUM"), (1, "LOW"))
NONE = "none"
UNMEASURED = "unmeasured"

# The CSV columns this module reads. Measured 2026-09-09; the file carries fourteen and
# a run missing any of these four cannot be scored, so it is refused rather than counted
# as a zero.
REQUIRED_COLUMNS = ("Object", "IsReportFacing", "ReportFacingGrade", "Evidence")

# A seed name is passed straight to a PowerShell [string[]] parameter, where a comma
# makes two seeds and a space or a quote makes something else entirely. Only the
# characters a real schema.object name uses are allowed through, and a leading hyphen is
# refused separately because PowerShell would read it as the next parameter name and
# bind the object to nothing.
NAME_OK = re.compile(r"^[A-Za-z0-9_.\[\]$#@][A-Za-z0-9_.\[\]$#@-]*$")

# The script's own console lines. Each is matched case-insensitively on a substring, so
# a change to the surrounding wording is survivable and a change to the phrase itself is
# caught by the tests rather than read as a clean answer.
_CLOSURE = re.compile(r"closure:\s*(\d+)\s*object", re.IGNORECASE)
_FACING = re.compile(r"REPORT-FACING objects in the closure\s*:\s*(\d+)", re.IGNORECASE)
_SEED_ABSENT = "seeds absent from this database"
_NO_CATALOG = "no catalog for"
_DEGRADED_SCAN = ("no definition text stored for",
                  "could not be found on disk",
                  "read no definitions at all")
_LEAVING_INSIDE = "leaving from inside this closure"

# The closure runs in seconds offline, 4.8 on the warehouse and longer on the main
# production server, where 2,977 definitions are read. The ceiling is here so a hung shell
# cannot hold the close open.
TIMEOUT_SECONDS = 300


class Unavailable(Exception):
    """The run could not be scored. Its message is what the Impact column says instead."""


def _shell(cmd):
    """One subprocess, as (returncode, stdout, stderr). The seam every test stubs.

    Nothing is raised on a non-zero exit here; the caller decides, because the script
    exits 0 for every degradation it can describe in its own output and a non-zero exit
    means PowerShell refused the call rather than the catalog having nothing to say.
    """
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=TIMEOUT_SECONDS)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _clean_name(object_name):
    """The seed name, or a ValueError naming what is wrong with it.

    A blank name would run the script with no seed and return a confident zero, and a
    comma would seed a second object the caller never asked about. Both would come back
    as an ordinary none, which is the one answer this module must never invent.
    """
    if not isinstance(object_name, str):
        raise ValueError("object_name is %r, which is not a name" % (object_name,))
    name = object_name.strip()
    if not name:
        raise ValueError("object_name is empty, so the script would run with no seed "
                         "and its zero would mean nothing")
    if not NAME_OK.match(name):
        raise ValueError(
            "object_name %r carries a character the script would read as something "
            "other than one object name" % (object_name,))
    return name


def _catalog_schemas(target):
    """{bare name: {schema, ...}} for one instance, or an Unavailable naming the target.

    A local CSV read and nothing else. It exists because the script throws the schema
    away before it walks anything, so this is the only place a schema-qualified seed can
    be checked, and because the bare name it does walk on can belong to more than one
    schema at once. Both keys and values are lowered, since the script's own comparers
    are OrdinalIgnoreCase throughout.
    """
    root = Path(CATALOG) / target
    names = {}
    read_any = False
    for filename, schema_col, name_col in CATALOG_SOURCES:
        path = root / filename
        if not path.exists():
            continue
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    name = (row.get(name_col) or "").strip()
                    schema = (row.get(schema_col) or "").strip()
                    if name and schema:
                        names.setdefault(name.lower(), set()).add(schema.lower())
            read_any = True
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            raise Unavailable("the catalog file %s could not be read: %s" % (path, exc))
    if not read_any:
        raise Unavailable(
            "there is no catalog on disk for %s, so the object's schema could not be "
            "checked and the script would have answered on the bare name alone"
            % (target,))
    return names


def _split_name(name):
    """(schema or None, bare name), the way the script's own line 74 splits a seed."""
    parts = [p.strip().strip("[]") for p in name.split(".")]
    bare = parts[-1]
    schema = parts[-2] if len(parts) > 1 and parts[-2] else None
    return schema, bare


def _count_csv(csv_path):
    """(readers, weak leads, ungraded rows), or an Unavailable naming the file.

    Ungraded rows are the third number because the script emits an empty IsReportFacing
    at its own line 351 for any closure member it could not match to a record in
    objects.csv, and such a row is an object nobody has judged rather than an object
    judged not to be a reader. One of the 623 rows in the member policy table's closure is
    one. Counting it silently as a non-reader is how a small closure holding a real
    reader could be understated with no signal at all, so it sets dark instead.

    UnicodeDecodeError and csv.Error are caught alongside OSError. A file written by a
    PowerShell 5.1 style redirect, a torn file and a field over the 131,072 character
    limit all raise one of the two, and letting either escape would take down the close
    screen rather than returning the unmeasured this module promises.
    """
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
            columns = reader.fieldnames or []
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise Unavailable("the script's CSV could not be read: %s" % (exc,))
    if not columns:
        raise Unavailable("the script wrote a CSV with no header, so there is nothing "
                          "to count and no way to tell it from a real zero")
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise Unavailable(
            "the script's CSV does not carry %s, so a reader could not be counted; the "
            "columns measured on 2026-09-09 were %s"
            % (", ".join(missing), ", ".join(REQUIRED_COLUMNS)))
    facing = [(r.get("IsReportFacing") or "").strip() for r in rows]
    readers_found = [f for f in facing if f == "1"]
    ungraded = [f for f in facing if f not in ("0", "1")]
    weak = [r for r in rows
            if (r.get("ReportFacingGrade") or "").strip() == "query-text-weak"
            and (r.get("IsReportFacing") or "").strip() != "1"]
    return len(readers_found), len(weak), len(ungraded)


def _run_script(object_name, target, csv_path):
    """(count, dark) for one object on one target, or an Unavailable naming the failure.

    count is report-facing objects in the closure. dark says the run could not see
    everything that might read the object, and is set by six per-run tests: the seed's
    closure carried dependents but no report-facing verdict, a closure row the script
    could not grade at all, the definition text scan was degraded, a weak-evidence lead
    sits in the closure uncounted, the closure reaches an edge that leaves this database,
    or the bare name the closure walks on belongs to more than one schema.

    The schema check runs before the shell, because the script cannot make it: it splits
    the schema off the seed and never looks at it again, so an unchecked bad schema comes
    back as another schema's closure with nothing in the output saying so.

    With no catalog configured there is nothing to run and nothing to read, and that is
    said before the target is looked at, since on such a machine every target is unknown
    and the honest reason is the missing catalog rather than the name that was asked for.
    """
    if SCRIPT is None or CATALOG is None:
        raise Unavailable(NO_CATALOG)
    if target not in TARGETS:
        raise Unavailable(
            "target %r is not one the catalog holds; the script accepts %s"
            % (target, ", ".join(TARGETS)))
    if not SCRIPT.exists():
        raise Unavailable("the impact script is not at %s" % (SCRIPT,))

    asked_schema, bare = _split_name(object_name)
    schemas = _catalog_schemas(target).get(bare.lower(), set())
    if asked_schema and schemas and asked_schema.lower() not in schemas:
        raise Unavailable(
            "%s holds no %s.%s; the catalog carries that name under %s, and the script "
            "matches on the bare name alone, so running it would have answered about "
            "another schema's object"
            % (target, asked_schema, bare, ", ".join(sorted(schemas))))
    multi_schema = len(schemas) > 1

    cmd = ["powershell", "-NonInteractive", "-NoProfile", "-File", str(SCRIPT),
           "-Table", object_name, "-Target", target, "-OutCsv", str(csv_path)]
    try:
        code, out, err = _shell(cmd)
    except subprocess.TimeoutExpired:
        raise Unavailable("the script did not finish inside %ds" % (TIMEOUT_SECONDS,))
    except OSError as exc:
        raise Unavailable("the script could not be run: %s" % (exc,))
    if code != 0:
        raise Unavailable("the script exited %d; stderr was %r"
                          % (code, (err or "").strip()[:200]))

    low = out.lower()
    if _NO_CATALOG in low:
        raise Unavailable(
            "there is no catalog for %s, so nothing about this object was measured; "
            "run Build-SqlCatalog.ps1 for it" % (target,))
    if _SEED_ABSENT in low:
        raise Unavailable(
            "%s holds no object of that name, no table and no dependency edge naming "
            "it, so the empty result is about the name rather than about readers"
            % (target,))

    closure = _CLOSURE.search(out)
    facing = _FACING.search(out)
    if not closure or not facing:
        raise Unavailable(
            "the script did not print its closure and report-facing lines, so the run "
            "cannot be scored")
    closure_size = int(closure.group(1))
    facing_said = int(facing.group(1))

    weak = 0
    ungraded = 0
    if closure_size == 0:
        count = 0
        if os.path.exists(csv_path):
            raise Unavailable(
                "the script reported an empty closure but wrote a CSV anyway, so the "
                "two accounts of the run disagree")
    else:
        # A non-empty closure is always written. A missing file there means the write
        # failed or the path moved, and reading that as zero readers is the exact
        # confident wrong zero this module exists to prevent.
        if not os.path.exists(csv_path):
            raise Unavailable(
                "the script reported a closure of %d object(s) but wrote no file, so "
                "no reader could be counted" % (closure_size,))
        count, weak, ungraded = _count_csv(csv_path)
        if count != facing_said:
            raise Unavailable(
                "the script's console reported %d report-facing object(s) and its CSV "
                "carries %d, so the run does not agree with itself"
                % (facing_said, count))

    dark = False
    if closure_size > 0 and count == 0:
        dark = True
    if weak or ungraded:
        dark = True
    if multi_schema:
        dark = True
    if _LEAVING_INSIDE in low:
        dark = True
    if any(marker in low for marker in _DEGRADED_SCAN):
        dark = True
    return count, dark


def _severity(count, dark):
    if count == 0:
        return UNMEASURED if dark else NONE
    for floor, name in BANDS:
        if count >= floor:
            return name
    return NONE


def _reason(count, dark, target):
    if count == 0 and not dark:
        return ("nothing in %s depends on it, so no report-facing object can reach it"
                % (target,))
    if count == 0:
        return ("the closure holds dependents but no captured report query text names "
                "any of them, and the query-text corpus does not cover every dataset")
    measured = "%d report-facing object(s) in the closure" % (count,)
    if dark:
        return measured + ", and the run has a blind spot that could hide more"
    return measured


def _names_from_csv(csv_path):
    """Report facing object names in the CSV's own row order, or [] when it is unreadable.

    Rows with an empty Object are skipped, so count can exceed len(names) and the caller
    keeps count as the measure. The seed itself appears when it is report facing.
    """
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
            return [(r.get("Object") or "").strip() for r in csv.DictReader(fh)
                    if (r.get("IsReportFacing") or "").strip() == "1"
                    and (r.get("Object") or "").strip()]
    except (OSError, UnicodeDecodeError, csv.Error):
        return []


def _verdict(severity):
    """none, readers or unmeasured, mapped from the severity without changing it."""
    if severity == NONE:
        return "none"
    if severity == UNMEASURED:
        return "unmeasured"
    return "readers"


def readers(object_name, target=DEFAULT_TARGET):
    """{"count", "severity", "dark", "reason", "names", "verdict"} for one object on one target.

    severity is none, LOW, MEDIUM, MAJOR or unmeasured. A zero is only none when the
    dependency graph itself was empty; every other zero, and every failure to run the
    script at all, comes back unmeasured with reason naming what happened, so the change
    table can never print a confident zero it did not measure. names lists the report
    facing objects in the order the script wrote them, and verdict folds severity to
    none, readers or unmeasured for the gate.
    """
    name = _clean_name(object_name)
    scratch = tempfile.mkdtemp(prefix="desk-impact-")
    csv_path = os.path.join(scratch, "closure.csv")
    try:
        try:
            count, dark = _run_script(name, target, csv_path)
        except Unavailable as exc:
            return {"count": 0, "severity": UNMEASURED, "dark": True,
                    "reason": str(exc), "names": [], "verdict": "unmeasured"}
        names = _names_from_csv(csv_path) if count else []
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    severity = _severity(count, dark)
    return {"count": count, "severity": severity, "dark": dark,
            "reason": _reason(count, dark, target), "names": names,
            "verdict": _verdict(severity)}
