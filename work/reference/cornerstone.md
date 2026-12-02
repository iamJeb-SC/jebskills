Read this when an Axis Code item is for the Cornerstone platform or one of its apps (hcrm among them) or the brief names a Cornerstone repository, when choosing a branch name in a Cornerstone repository, or when a push destination is in the record's `protected_branches`.

Repository. Axis Code work naming the Cornerstone platform goes to `C:\Git\Cornerstone-Platform` for observed-state and tooling work, or to a branch and draft pull request against `C:\Git\Cornerstone` for product code and schema, never a direct push. If the item and its parents leave the choice unclear, it is a gate question.

Branch name. Cornerstone's convention is `US<n>-<PascalSlug>` in place of `ab/<n>-<slug>`; the worktree is still cut off `origin/<default>` by name with `git -C <repo> worktree add`, and recorded at once with `run_record.set_worktree`. On an unmeasured branch list the gate passes a branch named for the run in either form.

Protected branch. Cornerstone master carries blocking policies (README "The policy read, and the trap in it" lists them), and so does any destination in `protected_branches`. The run pushes its own branch, opens a draft pull request with the work item linked explicitly and a squash merge, and stops, since the policies need a non-author reviewer and a green build. Both branches stay until the pull request merges; the worktree comes down once the draft is open, as SKILL.md's Report section sets out.

Cornerstone-Platform master and Power BI master carry no policy today, so on those an unlisted default branch is the run's to merge and push once the falsifier clears it.
