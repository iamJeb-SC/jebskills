Read this before calling `run_record.add_hands` with a structured `check`, and before touching a hands row's closing with `release_hands` or `reask_hands`.

`check` is free text or a structured check of a kind in `run_record.HANDS_CHECK_KINDS`, each with an optional `expect` of true or false:

```
{"kind": "path_exists", "path": ...}
{"kind": "file_contains", "path": ..., "text": ...}
{"kind": "git_ancestor", "repo": ..., "commit": ..., "ref": ...}
```

`run_record.check_shape` validates the dict and its refusal names what is wrong. In short: a path is a local drive path Windows can name; `text` is one line of 1 to 500 characters; a commit is all 40 hex digits, since a short one can name a branch; a ref starts with a letter or digit, runs to at most 200 characters and holds no `..`.

Prefer a structured check: `/desk check` runs it and clears a passing row, while a free-text row waits for Jon's `/desk done`. The desk re-asks a row open 14 days and drops a non-blocking one 14 days after that, marked done rather than deleted; a row whose `blocks` is not exactly false is never dropped.

`run_record.release_hands` writes those closings, and only to a file `run_record.record_files` names for that exact item; `run_record.reask_hands` writes the re-asks. Both take the `expect` fields the caller read off the row and refuse, with the reason, an entry that does not match or a closing the row does not allow. `run_record.release_hands_all` closes every open copy of one row across the item's records together, and only when they are the same row apart from `precondition`, `since` and `reasked`. Never work around a refusal.

`add_hands` does not add a row that one of the item's records already holds open as the same row, apart from `precondition` and `since`, so running an item again does not leave a second copy of a step Jon still owes.

README "The record" describes the hands field in full.
