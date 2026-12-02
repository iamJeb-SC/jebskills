Read this before naming the class of, or asking for the word on, any write to `sdproddw` (sqlcmd, a script, an exec), and when the gate denies an interpreter-led command for a reason other than a script it cannot find.

How the gate classes a write on `sdproddw`, so the class named at the gate matches what the gate will decide:

- The catalog closure grades only views, procedures and functions. A table, or a view or function with an empty closure, is checked against the PBIP corpus under `PowerBI_Files`: a hit is readers, naming the report folders; no hit is unmeasured, the corpus not being the whole tenant. A view, procedure or function itself report-facing is readers even with an empty closure. Only an object that is no table, view or function (a procedure) can come back none, with an empty closure and no blind spot.
- An exec of a schema-qualified procedure is classed by what the catalog shows it referencing, one level. No edges: unmeasured, and no declaration lifts it. A reference to another procedure, dynamic SQL, or a reference marked unresolved or caller dependent: production.
- Fail closed to `prod-write`: a mutation the extractor cannot name (exec of a variable, `bcp`, `sp_executesql`); a script or `-i` file over the read cap; an undecodable UTF-16 file; any sqlcmd directive line (`:r`, `:connect`, `:setvar`, `:out`, `:exit`, `:on error`, `!!`); a `$(` substitution or a `-v` or `-variables` flag; a database switch off `sdproddw` by flag, connection string key or `SQLCMDDBNAME`. An `-i` file is read for its objects. Select into, grant, deny, revoke and enable or disable trigger are never relaxed.
- Readers results are cached seven days; a lookup has 20 seconds per call and 10 per object, and objects not reached are unmeasured, cached ten minutes. The gate hook has a 45 second timeout.
- The `prod-write` denial carries the readers verdict, count and names, which the desk block's `readers` field reports, and offers `approve` here or `approve <item>` in the desk.

The store fence. While a run is live an interpreter-led command is denied when it, a script a `py` or `powershell -File` command runs (read like `sqlcmd -i`), a heredoc body or a piped producer names a store writer or file (`_STORE_WRITERS` and `_STORE_FILES` in `gate_production.py`), when it runs from the tooling folder, or when it names a missing script; a `-m` module in the working directory and a `<` stdin script are read too. The denial says which. The fence stops an accidental write, not a determined one, which is why the falsifier passes matter.

Never write remote, push, branch, url or alias git config; the gate refuses it. `git mv` and `git apply` count as writes, and a write is judged by its target, not a redirection character.

README "How a write on sdproddw is classed" holds the full rules, the whole store fence and its gaps.
