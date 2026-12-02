Read this at the gate when the item is a wide Feature or Epic sitting in an old sprint and the run's work is a thin slice of it.

Never drag a wide Feature or Epic in an old sprint into the current one for a thin slice of work. Offer a child Task at the gate instead, as one of the gate questions with its recommended answer.

On Jon's word, create it with `ado_write.create_item(project, "Task", title, description)` and read it back with `ado_read.read_item`, stopping on a mismatch as for any write. Link it to its parent:

```
az boards work-item relation add --id <task> --relation-type parent --target-id <feature> --org https://sevencorners.visualstudio.com/
```

Move it with `ado_write.ensure_current_iteration(task, "child task")`, and work that Task, its number in every commit and in the record. Without the word, work the Feature and let it move.
