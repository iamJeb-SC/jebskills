### How a production write is classed

Classes: `azure-mutate`, `prod-write`, `preprod-write`, `workspace-publish`, `default-branch-push`, `grant`, `outbound-message`, `mcp-write`, `salesforce-write`. `preprod-write` needs no word: it goes through and is logged on the record as `preprod_writes`.

A host in the site file's `production.hosts` is `prod-write` always; with none listed, no host is. Only a host also in `production.preprod_hosts` is relaxed, outside the schemas `production.always` lists for it: `prod-write` when the object has report-facing or unmeasured readers, `preprod-write` when nobody reads it.

Any write to a relaxed host (sqlcmd, a script, an exec): read `reference/sqlcmd-and-store-fence.md` before naming its class or asking for the word. A brief whose `## Production` section lists a pre-production declaration, or an object on a relaxed host that comes back unmeasured: read `reference/preprod-declarations.md`.

While a run is live the gate denies any command reaching the state store's writers or files, and any change under `<tooling>\work` (this file and `reference/` included) or to Jon's `settings.json`; no word opens it, and changing the gate is a conversation with Jon. A command running a script is denied when the script cannot be found at gate time, so write it in an earlier call and name it by an absolute literal path. Any other interpreter-led denial: read `reference/sqlcmd-and-store-fence.md`.
