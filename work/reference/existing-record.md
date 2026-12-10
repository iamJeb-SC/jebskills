A live record for this item (`run_record.is_live(rec)`) means the run is under way: read it, never start a second. `run_record.start` refuses a second record for an item, so finish an old one at done, orphaned or stale with `run_record.finish(item)` first; a follow-up after finish starts a new record. To pick up a dead run's tree, start a new record and `set_worktree` to it after checking its `git status`.

Resuming after a gap or a restart: `run_record.touch(item)` first, which moves the record onto this session and reopens an orphaned one at its old phase.
