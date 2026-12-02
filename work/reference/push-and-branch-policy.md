Read this when `policy.protected_branches(repo, refresh=True)` raises `PolicyUnknown`, or when the gate denies a push and the reason is not plain.

On `PolicyUnknown`, start the record passing nothing for `protected_branches` and say so at the gate. The gate then passes only a push to a branch named for the run (`ab/<n>-...`, `US<n>-...`) until `run_record.refresh_policy(item)` succeeds, which writes a fresh list onto the record; it refuses an empty first read and always keeps the default branch. A tooling run on `tooling/<slug>` cannot push until then. A `PolicyUnknown` naming an az failure is an expired credential: read `credential-expiry.md`.

With no tracker there is no policy to read and az is never asked: the one protected branch is the repository's default, read from `refs/remotes/origin/HEAD` in the local repository with no network call. Where that ref is missing `PolicyUnknown` says so and no credential is behind it: run `git -C <repo> remote set-head origin -a`, then `run_record.refresh_policy(item)`, and until then the gate refuses every push by the run. The run pushes its own branch, `ab/<key>`, and the merge to the default branch is Jon's, by a pull request where the remote takes one.

Measure only through `policy.protected_branches`. Never read policies off `az repos policy list`, which returns an empty list for a repository with real policies (README "The policy read, and the trap in it").

Every push is decided by its named destination, so name it: `git -C <worktree> push origin ab/<n>-<slug>`. The gate refuses a bare `git push` or `git push origin HEAD`, a destination the shell expands, a push through a git alias, and a push rerouted by remote, push, branch, url or alias config, and its denial says which. A refresh never shortens the list, so a branch whose policy is removed mid-run stays protected for that run.

`run_record.request_classes` accepts `default-branch-push` and `salesforce-write`, but neither has a word, so never request either; the rule stands on its own.
