Read this before moving any item other than the one being worked into a sprint, or when a state move or commit left the item outside the current sprint. With no tracker there is no sprint: `ensure_current_iteration` does nothing and returns None, and that is the step done.

`ado_write.set_state` moves the item into the team's current sprint in the same patch as the state. A commit under the item's AB# first calls `ado_write.ensure_current_iteration(item, "commit")`. Nothing else moves the sprint: no comment and no relation.

Only the worked item moves, never its parent; a Feature or Epic moves only when it is the item worked (for a thin slice of a wide one, `child-task.md`). A Closed or Removed item never moves, though the move travels with a state move to Closed. With no current sprint the state moves alone. A project the site file gives no team in `tracker.project_team` is skipped.

`ensure_current_iteration` refuses with its reason; take a refusal to Jon rather than around it.
