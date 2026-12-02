Read this when /work arrives as free text with no `AB#` or item number, before anything else.

Hold the text as the seed. Do not create a work item at intake: recon, the draft and the gate run first, and the item is created once the gate is answered, before the worktree is cut. Until it exists the run has no number, so hold recon's baseline candidates and start the record after the item exists.

Once the gate is answered, create the item with `ado_write.create_item(project, wit_type, title, description)`, which lints and raises on a block. It does not read back, and it has never been proven live, so read the item back with `ado_read.read_item`; if title, description or assignee did not land as sent, stop and tell Jon the number and the mismatch. Then start the record under that number, as SKILL.md's Profile section sets out, and add recon's baselines with `run_record.add_baseline`.

A record may be keyed by a slug rather than a bare number, such as `94271-pmweight` or `axis-bridge-hardening`. `run_record.start` refuses a key that reads as a number but is not all digits, such as `ab94268`, because a typed word would read it as that item; key by the number itself or by a slug that does not read as one. Jon's `approve <item>`, `decline <item>` and `release <item>` take a record's slug key typed exactly, case included.

With a desk address, the handback's second line names any item created for a slug (see `desk-station.md`).
