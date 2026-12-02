r"""Who reads this object, asked of the offline SQL catalog, for the production gate.

lookup(host, schema, object) answers one question for action_class: does anything a
report faces depend on this object. It runs _SqlCatalog/_scripts/Find-ImpactedObjects.ps1
the way the desk's impact.py does and reads the same two outputs, the console lines and
the CSV. The script is offline, so nothing here reaches a server, and it must stay that
way. The desk module is the reference for every rule below; this copy is smaller because
the gate only needs three answers and the hook has to run from an installed folder that
cannot import the desk.

The verdict is none, readers or unmeasured. readers is any report-facing row in the
closure. none is claimed only when the dependency graph itself was empty and no blind spot
fired, because a closure with dependents and no report-facing row means the query-text
corpus was silent, and the corpus does not cover every dataset, so that is unmeasured.
Anything that goes wrong, the script missing, a non-zero exit, a timeout, a CSV that
disagrees with the console, an unreadable catalog, is unmeasured, never none. The gate
treats unmeasured as production, so every failure here fails closed.

The result is cached for seven days in a JSON file beside the marker store, keyed
host.schema.object, so the hook pays for the script once a week per object. An unmeasured
answer is cached for ten minutes only, so a failure is not remembered for a week but a
burst of calls does not pay the timeout each time.

Which repository holds the catalog, and which instances it covers, come from the site file
as catalog.repo and catalog.targets. An install with no catalog has neither, and then every
lookup answers unmeasured with the reason that no catalog is configured: never none, and
never an error the caller has to catch.
"""

import csv
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import siteconfig

# Named by the site file, because the installed copy sits under the user profile and
# counting parents from this file pointed the script path at a folder that does not exist
# there. The override is for tests. None when the site names no catalog and nothing
# overrides it, and SCRIPT, CATALOG and CORPUS are then None as well.
_REPO_NAMED = os.environ.get("WORK_READERS_REPO") or siteconfig.get("catalog.repo")
REPO = Path(_REPO_NAMED) if _REPO_NAMED else None
CATALOG = REPO / "_SqlCatalog" if REPO else None
SCRIPT = CATALOG / "_scripts" / "Find-ImpactedObjects.ps1" if REPO else None
CORPUS = REPO / "PowerBI_Files" if REPO else None

TARGETS = tuple(str(target).strip().lower()
                for target in siteconfig.get("catalog.targets", []) if str(target).strip())
TIMEOUT_SECONDS = 10
OVERALL_SECONDS = 20
CACHE_NAME = "readers-cache.json"
CACHE_DAYS = 7
UNMEASURED_CACHE_SECONDS = 600
DEFAULT_CACHE_DIR = siteconfig.state_root()
NO_CATALOG = "no catalog is configured on this machine, so who reads this was not measured"

NONE = "none"
READERS = "readers"
UNMEASURED = "unmeasured"

NAME_OK = re.compile(r"^[A-Za-z0-9_.\[\]$#@][A-Za-z0-9_.\[\]$#@-]*$")
_CLOSURE = re.compile(r"closure:\s*(\d+)\s*object", re.IGNORECASE)
_FACING = re.compile(r"REPORT-FACING objects in the closure\s*:\s*(\d+)", re.IGNORECASE)
_SEED_ABSENT = "seeds absent from this database"
_NO_CATALOG = "no catalog for"
_DEGRADED_SCAN = ("no definition text stored for", "could not be found on disk",
                  "read no definitions at all")
_LEAVING_INSIDE = "leaving from inside this closure"
CATALOG_SOURCES = (("objects.csv", "SchemaName", "ObjectName"),
                   ("tables.csv", "SchemaName", "ObjectName"),
                   ("dependencies.csv", "RefSchema", "RefEntity"))


class Unavailable(Exception):
    """The run could not be scored. The message becomes the reason on the result."""


def _shell(cmd, timeout=None):
    """One subprocess as (returncode, stdout, stderr). The seam the tests stub."""
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout or TIMEOUT_SECONDS)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _result(verdict, reason, count=0, names=None, dark=False, ran=False):
    """ran says the script actually ran and printed a scorable answer, which is what a
    declaration of pre-production is allowed to lift a dark result from."""
    severity = {NONE: "none", READERS: "readers", UNMEASURED: "unmeasured"}[verdict]
    return {"count": count, "names": list(names or []), "severity": severity,
            "dark": dark, "reason": reason, "verdict": verdict, "ran": ran}


def _catalog_schemas(target):
    """{bare name: {schema, ...}} for one instance, from the catalog CSVs on disk."""
    if CATALOG is None:
        raise Unavailable(NO_CATALOG)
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
        raise Unavailable("there is no catalog on disk for %s, so the schema could not "
                          "be checked" % (target,))
    return names


def _is_table(target, schema, name):
    """Whether the catalog lists this object as a user table.

    The closure the script walks never contains its own table seed and grades only
    modules, so a table with a closure of zero says nothing about who reads it.
    """
    if CATALOG is None:
        return False
    path = Path(CATALOG) / target / "tables.csv"
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                if ((row.get("SchemaName") or "").strip().lower() == schema.lower()
                        and (row.get("ObjectName") or "").strip().lower() == name.lower()):
                    return True
    except (OSError, UnicodeDecodeError, csv.Error):
        return False
    return False


_TRUE = ("1", "true", "yes")
_DYNAMIC_TRUE = ("1", "true", "yes", "y", "-1")


def _truthy(value):
    return str(value or "").strip().lower() in _TRUE


def is_procedure(host, schema, name):
    """Whether the catalog lists this object as a stored procedure."""
    row = _seed_row(host.lower(), schema, name)
    return bool(row) and "PROCEDURE" in str(row.get("ObjectType") or "").upper()


def _seed_row(target, schema, name):
    """The seed's own row in objects.csv, or None when it is not a module in the catalog."""
    if CATALOG is None:
        return None
    path = Path(CATALOG) / target / "objects.csv"
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                if ((row.get("SchemaName") or "").strip().lower() == schema.lower()
                        and (row.get("ObjectName") or "").strip().lower() == name.lower()):
                    return row
    except (OSError, UnicodeDecodeError, csv.Error):
        return None
    return None


def referenced(host, schema, name):
    """The (schema, object) pairs a procedure or other module references, per the catalog.

    From dependencies.csv, one level, as the catalog recorded them. None when there are no
    usable edges at all: the file is missing or unreadable, it holds no row for any object,
    or the module references something outside this database, which this cannot measure. An
    empty list is a module the catalog has no edges for, which the caller must not read as
    having nothing to touch. With no catalog configured the answer is None as well.
    """
    if CATALOG is None:
        return None
    path = Path(CATALOG) / host.lower() / "dependencies.csv"
    seed = _seed_row(host.lower(), schema, name)
    if seed and str(seed.get("IsDynamicSql") or "").strip().lower() in _DYNAMIC_TRUE:
        return None
    pairs, rows_seen = [], 0
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                rows_seen += 1
                if ((row.get("ReferencingSchema") or "").strip().lower() != schema.lower()
                        or (row.get("ReferencingName") or "").strip().lower() != name.lower()):
                    continue
                if (row.get("RefServer") or "").strip() or (row.get("RefDatabase") or "").strip():
                    return None
                ref_schema = (row.get("RefSchema") or "").strip().lower()
                entity = (row.get("RefEntity") or "").strip().lower()
                resolved = row.get("Resolved")
                if resolved is not None and resolved.strip() != "1":
                    return None
                if _truthy(row.get("IsCallerDependent")):
                    return None
                if ref_schema and not entity:
                    return None
                if not ref_schema and entity:
                    # An edge the catalog could not resolve to a schema, which is what a
                    # dynamic or ambiguous reference looks like. Not measurable.
                    return None
                if ref_schema and entity and (ref_schema, entity) not in pairs:
                    pairs.append((ref_schema, entity))
    except (OSError, UnicodeDecodeError, csv.Error):
        return None
    return pairs if rows_seen else None


def _report_name(path):
    rel = Path(path).relative_to(CORPUS).parts
    for part in rel:
        if part.lower().endswith((".semanticmodel", ".report")):
            return part.rsplit(".", 1)[0]
    return "/".join(rel[:-1]) or rel[-1]


def _scan_corpus(schema, name, deadline=None):
    """Names of the report folders whose TMDL or M text reads schema.name, or None if cut short.

    Matches Schema="s",Item="t" with any spacing and the two part name as a whole word,
    bracketed or not, all case folded. The corpus is the PBIP files in this repository and
    not the tenant, so a miss proves nothing.
    """
    s, t = re.escape(schema.lower()), re.escape(name.lower())
    if CORPUS is None:
        return None
    quote = r'["\\]+'
    schema_key = r'schema\s*=\s*%s%s%s' % (quote, s, quote)
    item_key = r'item\s*=\s*%s%s%s' % (quote, t, quote)
    # The two keys in either order, since a navigation record is not ordered.
    navigation = re.compile(r'%s\s*,\s*%s|%s\s*,\s*%s'
                            % (schema_key, item_key, item_key, schema_key))
    dotted = re.compile(r"(?<!\w)\[?%s\]?\s*\.\s*\[?%s\]?(?!\w)" % (s, t))
    found = []
    for folder, _dirs, files in os.walk(CORPUS):
        if deadline is not None and time.monotonic() > deadline:
            return None
        for filename in files:
            if not filename.lower().endswith((".tmdl", ".m", ".pq")):
                continue
            path = os.path.join(folder, filename)
            try:
                with open(path, "rb") as fh:
                    text = fh.read(2_000_000).decode("utf-8", "ignore").lower()
            except OSError:
                continue
            if navigation.search(text) or dotted.search(text):
                label = _report_name(path)
                if label not in found:
                    found.append(label)
    return found


def _read_csv(csv_path):
    """(report-facing names, weak leads, ungraded rows) from the script's CSV."""
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
            columns = reader.fieldnames or []
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise Unavailable("the script's CSV could not be read: %s" % (exc,))
    missing = [c for c in ("Object", "IsReportFacing", "ReportFacingGrade", "Evidence")
               if c not in columns]
    if missing:
        raise Unavailable("the script's CSV does not carry %s" % ", ".join(missing))
    names, weak, ungraded = [], 0, 0
    for row in rows:
        facing = (row.get("IsReportFacing") or "").strip()
        if facing == "1":
            names.append((row.get("Object") or "").strip())
        else:
            if facing != "0":
                ungraded += 1
            if (row.get("ReportFacingGrade") or "").strip() == "query-text-weak":
                weak += 1
    return names, weak, ungraded


def _measure(host, schema, name, deadline=None):
    if CATALOG is None or SCRIPT is None:
        raise Unavailable(NO_CATALOG)
    if os.name != "nt":
        raise Unavailable("the impact script runs under Windows PowerShell, which is not "
                          "available on this platform")
    target = host.lower()
    if target not in TARGETS:
        raise Unavailable("target %r is not one the catalog holds" % (host,))
    seed = "%s.%s" % (schema, name)
    for part in (schema, name):
        if not part or not NAME_OK.match(part) or "." in part:
            raise Unavailable("%r is not a plain schema and object name" % (seed,))
    if not Path(SCRIPT).exists():
        raise Unavailable("the impact script is not at %s" % (SCRIPT,))

    # The script keeps only the last part of a qualified seed, so a schema the catalog
    # does not hold for that bare name would be answered as another schema's object.
    schemas = _catalog_schemas(target).get(name.lower(), set())
    if schemas and schema.lower() not in schemas:
        raise Unavailable("%s holds no %s; the catalog carries that name under %s"
                          % (target, seed, ", ".join(sorted(schemas))))
    multi_schema = len(schemas) > 1

    scratch = tempfile.mkdtemp(prefix="work-readers-")
    csv_path = os.path.join(scratch, "closure.csv")
    try:
        cmd = ["powershell", "-NonInteractive", "-NoProfile", "-File", str(SCRIPT),
               "-Table", seed, "-Target", target, "-OutCsv", csv_path]
        remaining = TIMEOUT_SECONDS if deadline is None else deadline - time.monotonic()
        if remaining <= 0:
            raise Unavailable("the %d second deadline for this call passed before this "
                              "object was reached" % OVERALL_SECONDS)
        try:
            code, out, err = _shell(cmd, min(TIMEOUT_SECONDS, remaining))
        except subprocess.TimeoutExpired:
            raise Unavailable("the script did not finish inside %ds"
                              % min(TIMEOUT_SECONDS, remaining))
        except OSError as exc:
            raise Unavailable("the script could not be run: %s" % (exc,))
        if code != 0:
            raise Unavailable("the script exited %d: %s" % (code, (err or "").strip()[:200]))
        low = out.lower()
        if _NO_CATALOG in low:
            raise Unavailable("there is no catalog for %s" % target)
        if _SEED_ABSENT in low:
            raise Unavailable("%s holds no object of that name, so the empty result is "
                              "about the name and not about readers" % target)
        closure = _CLOSURE.search(out)
        facing = _FACING.search(out)
        if not closure or not facing:
            raise Unavailable("the script did not print its closure and report-facing "
                              "lines, so the run cannot be scored")
        closure_size = int(closure.group(1))
        facing_said = int(facing.group(1))
        names, weak, ungraded = [], 0, 0
        if closure_size == 0:
            if os.path.exists(csv_path):
                raise Unavailable("the script reported an empty closure but wrote a CSV")
        else:
            if not os.path.exists(csv_path):
                raise Unavailable("the script reported a closure of %d object(s) but "
                                  "wrote no file" % closure_size)
            names, weak, ungraded = _read_csv(csv_path)
            if len(names) != facing_said:
                raise Unavailable("the console reported %d report-facing object(s) and "
                                  "the CSV carries %d" % (facing_said, len(names)))
    finally:
        try:
            for leftover in Path(scratch).iterdir():
                leftover.unlink()
            Path(scratch).rmdir()
        except OSError:
            pass

    dark = bool(multi_schema or weak or ungraded or _LEAVING_INSIDE in low
                or (closure_size > 0 and not names)
                or any(marker in low for marker in _DEGRADED_SCAN))
    if names:
        return _result(READERS, "%d report-facing object(s) in the closure" % len(names),
                       count=len(names), names=names, dark=dark, ran=True)
    # The closure never holds its own seed, so the seed's own grade is read here. A module
    # that a report names directly comes back readers whatever its closure says.
    row = _seed_row(target, schema, name)
    if row and (_truthy(row.get("IsReportFacing")) or _truthy(row.get("IsReportFacingLead"))):
        return _result(READERS, "%s.%s is itself report-facing in the catalog" % (schema, name),
                       count=1, names=["%s.%s" % (schema, name)], dark=dark, ran=True)
    kind = (row.get("ObjectType") if row else "") or ""
    scanned = _is_table(target, schema, name) or "VIEW" in kind.upper() or "FUNCTION" in kind.upper()
    if closure_size == 0 and scanned:
        hits = _scan_corpus(schema, name, deadline)
        if hits:
            return _result(READERS, "%d report(s) in the corpus read it" % len(hits),
                           count=len(hits), names=hits, dark=dark, ran=True)
        return _result(UNMEASURED, "table with no SQL dependents; the report corpus scan "
                       "found no reader but the corpus is not the whole tenant",
                       dark=True, ran=True)
    if closure_size == 0 and not dark:
        return _result(NONE, "nothing in %s depends on %s, so no report-facing object "
                       "can reach it" % (target, seed), ran=True)
    return _result(UNMEASURED, "no report-facing reader was found but the run has a "
                   "blind spot, so the zero is not trusted", dark=True, ran=True)


def _cache_file(cache_dir):
    return Path(cache_dir if cache_dir is not None else DEFAULT_CACHE_DIR) / CACHE_NAME


def _read_cache(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def lookup(host, schema, object_name, cache_dir=None, now=None, deadline=None):
    """{count, names, severity, dark, reason, verdict} for one object on one host."""
    schema = str(schema or "").strip().strip("[]").strip()
    object_name = str(object_name or "").strip().strip("[]").strip()
    key = ("%s.%s.%s" % (host, schema, object_name)).lower()
    now = time.time() if now is None else now
    path = _cache_file(cache_dir)
    hit = _read_cache(path).get(key)
    if isinstance(hit, dict) and isinstance(hit.get("result"), dict):
        life = (UNMEASURED_CACHE_SECONDS if hit["result"].get("verdict") == UNMEASURED
                else CACHE_DAYS * 86400)
        if isinstance(hit.get("at"), (int, float)) and 0 <= now - hit["at"] < life:
            return hit["result"]
    try:
        result = _measure(host, schema, object_name, deadline)
    except Unavailable as exc:
        result = _result(UNMEASURED, str(exc), dark=True)
    except Exception as exc:  # the gate must get an answer, and the answer is unmeasured
        result = _result(UNMEASURED, "the lookup failed: %s" % (exc,), dark=True)
    try:
        cache = _read_cache(path)
        cache[key] = {"at": now, "result": result}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except OSError:
        pass
    return result
