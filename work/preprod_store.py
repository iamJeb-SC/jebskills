"""Where a concern's pre-production declarations live, and the rules for writing one.

The file is preproduction.json in the state folder beside the run records and the approval
markers, which is the folder the production gate already refuses every write into. That is
the whole point of keeping it here: a declaration used to sit in the desk's concern.json,
a file a run could edit, so a run could declare its own writes safe. Now the only writer is
the typed word handled in gate_prompt, which a run cannot type.

The validation is the desk's own. The host is stripped, lowercased and cut at the first dot,
and only a host the site file lists under production.preprod_hosts is accepted. The schema
has its brackets and case stripped and a schema under production.refused_schemas is refused,
because it is production whatever anyone declares. An install with no site file accepts no
host at all, so nothing can be declared there. The until date has to parse as
an ISO date written with hyphens, not in the past and not more than one calendar year out. A blank
note is refused, and so is a schema literally named drop, which the typed word would read as
the drop form. Declaring the same concern, host and schema again replaces the earlier entry.

declare and retract refuse unless WORK_STATE_REAL is 1, the same opt-in the run record store
asks for. That fence stops an accidental call, a test or a probe that never meant to touch
the live store. It does not stop a program a run writes and executes, which can set the
variable itself and reach the store; that is the ceiling the approval markers have always had,
and the gate's defence against it is the refusal to let a run name or write the folder.
"""

import json
import os
import re
from datetime import date, datetime
from pathlib import Path

import siteconfig


def _lowered(values):
    return tuple(str(value).strip().lower() for value in values or () if str(value).strip())


STORE_DIR = siteconfig.state_root()
FILE_NAME = "preproduction.json"
ACCEPTED_HOSTS = _lowered(siteconfig.get("production.preprod_hosts", []))
# Jon's list, the same one action_class keeps as ALWAYS_PRODUCTION.
REFUSED_SCHEMAS = _lowered(siteconfig.get("production.refused_schemas", []))


def path(store_dir=None):
    return Path(store_dir if store_dir is not None else STORE_DIR) / FILE_NAME


def _today():
    return date.today()


def _opt_in():
    if os.environ.get("WORK_STATE_REAL") != "1":
        raise PermissionError("the declaration store is only written by a process that said "
                              "it means to, with WORK_STATE_REAL=1")
    # The variable is something a run can set for itself, so it is not the real fence. A
    # caller that belongs to a live run, by session id or by its session process, is a run
    # and not the desk, and is refused whatever the variable says.
    try:
        import run_record
        owns = run_record.caller_owns_a_run()
    except Exception as exc:
        raise PermissionError("could not tell whether the caller is a run (%s), so the "
                              "declaration store stays closed" % (exc,))
    if owns:
        raise PermissionError("a run cannot write declarations; the desk does")


def _host(value):
    host = str(value or "").strip().lower().split(".")[0]
    if host not in ACCEPTED_HOSTS:
        raise ValueError("host %r is not one a declaration can name; only %s"
                         % (value, ", ".join(ACCEPTED_HOSTS)
                            or "a host the site file lists, and it lists none"))
    return host


def _schema(value):
    schema = str(value or "").strip().strip("[]").strip().lower()
    if not schema or any(c in schema for c in "./\\ "):
        raise ValueError("schema %r is not a plain schema name" % (value,))
    return schema


def _concern(value):
    name = str(value or "").strip()
    if not name or any(c in name for c in "\\/:") or name in (".", ".."):
        raise ValueError("concern %r is not a plain name" % (value,))
    return name


def _read(store_dir):
    try:
        data = json.loads(path(store_dir).read_text(encoding="utf-8"))
        entries = data.get("entries") if isinstance(data, dict) else None
        return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    except (OSError, ValueError):
        return []


def _write(entries, store_dir):
    # The same opt-in declare and retract ask for. _write was reachable on its own, and a
    # store_dir of None is the live store.
    _opt_in()
    target = path(store_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps({"entries": entries}, indent=2), encoding="utf-8")
    os.replace(temp, target)


def declare(concern, host, schema, until, note, store_dir=None, today=None, by=None):
    """Record that host.schema is pre-production for this concern until a date."""
    _opt_in()
    by = str(by or os.environ.get("CLAUDE_CODE_SESSION_ID") or "").strip()
    if not by:
        raise ValueError("a declaration records the session that made it, and none was given")
    concern, host, schema = _concern(concern), _host(host), _schema(schema)
    if schema in REFUSED_SCHEMAS:
        raise ValueError("schema %s is production on %s whatever a concern declares"
                         % (schema, host))
    if schema == "drop":
        raise ValueError("a schema named drop cannot be declared, since the typed word "
                         "would read it as the drop form")
    text = str(until).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("until %r is not a hyphenated ISO date such as 2026-12-31" % (until,))
    try:
        until = date.fromisoformat(text)
    except ValueError:
        raise ValueError("until %r is not a real date" % (text,))
    today = today or _today()
    if until < today:
        raise ValueError("until %s is in the past" % until.isoformat())
    try:
        horizon = today.replace(year=today.year + 1)
    except ValueError:  # 29 February
        horizon = today.replace(year=today.year + 1, day=28)
    if until > horizon:
        raise ValueError("until %s is more than one year out, and a declaration is for "
                         "weeks, not years" % until.isoformat())
    until = until.isoformat()
    note = str(note or "").strip()
    if not note:
        raise ValueError("a declaration needs a note saying why")
    entries = [e for e in _read(store_dir)
               if not (e.get("concern") == concern and e.get("host") == host
                       and e.get("schema") == schema)]
    entry = {"concern": concern, "host": host, "schema": schema, "until": until,
             "note": note, "by": by,
             "at": datetime.now().isoformat(timespec="seconds")}
    entries.append(entry)
    _write(entries, store_dir)
    return entry


def retract(concern, host, schema, store_dir=None, by=None):
    """Remove a declaration. True when there was one to remove."""
    _opt_in()
    by = str(by or os.environ.get("CLAUDE_CODE_SESSION_ID") or "").strip()
    if not by:
        raise ValueError("a retraction needs the session that makes it, and none was given")
    concern, host, schema = _concern(concern), _host(host), _schema(schema)
    entries = _read(store_dir)
    kept = [e for e in entries
            if not (e.get("concern") == concern and e.get("host") == host
                    and e.get("schema") == schema)]
    if len(kept) == len(entries):
        return False
    _write(kept, store_dir)
    return True


def live(concern, store_dir=None, today=None):
    """This concern's declarations, each with an expired flag, or an empty list."""
    try:
        concern = _concern(concern)
    except ValueError:
        return []
    today = today or _today()
    # An entry written by a session that has an unfinished run record is a run's own
    # declaration, whatever got it past the writer, so it is not honoured. If that cannot be
    # worked out, nothing is.
    try:
        import run_record
        runs = run_record.unfinished_sessions()
    except Exception:
        return []
    found = []
    for entry in _read(store_dir):
        if entry.get("concern") != concern:
            continue
        if not entry.get("by") or entry.get("by") in runs:
            continue
        # Only a stamp the desk backs counts: the writer's session has to be marked active
        # for this concern, which a run cannot arrange.
        if not run_record.desk_names_concern(entry.get("by"), concern):
            continue
        try:
            expired = today > date.fromisoformat(str(entry.get("until", ""))[:10])
        except ValueError:
            expired = True
        found.append(dict(entry, expired=expired))
    return found
