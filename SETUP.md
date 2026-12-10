# Setting up a machine of your own

A fresh clone installs with no site folder and works, but it knows nothing about your place. It has no tracker, calls nothing production and tells its agents only four generic rules. This file is the worksheet for changing that. It lists what such a machine is missing, points at a starter folder to copy, and asks the questions in the order worth answering them. [README.md](README.md) has the install guide and the full table of keys, and this file is the short way in.

## What a machine with no site folder is missing

| What | What it has until you say otherwise | Where you say it |
| --- | --- | --- |
| A tracker | None. An item is a short name and a notes file. | `tracker` in `site.json` |
| Production hosts | None. No command is a production write because of the host it names. | `production.hosts` |
| Schemas that are always production | None. | `production.always` |
| Hosts where a write can be shown to be pre-production | None. | `production.preprod_hosts`, `production.preprod_databases`, `production.refused_schemas` |
| Read-only query helpers | None. A helper's own source is read like any other script a command runs. | `production.read_helpers` |
| A SQL catalog | None. Who reads a database object is not measured. | `catalog` |
| The desk's folder | `<home>/desk`. | `desk.root` |
| House rules for agents | Four generic rules. | `house.md` |
| Agents of your own | The generic recon and falsifier. | `agents/recon.md`, `agents/falsifier.md` |
| Notes the skills read on a trigger | None. | `reference/` |
| The tone lint after each file write | Installed, not wired. | `tone.hook` |
| The commit and pull request text check | Installed, not wired. | `commit_text.hook` |
| A canvas | nodeterm's own shim when it is installed, pasted prompts when it is not. | `canvas.shim` |

## Copy the starter folder

`site-template` in this repository is a site folder with every key present and nothing filled in. Copy it somewhere outside this repository, because a site folder holds what is private to one machine and this repository holds nothing that is.

```
cp -r <repo>/site-template <home>/jebskills-site
```

Any folder will do, and a private repository of its own is a good place for it. Installed as it stands, the copy gives the same machine as no site folder at all, so you can fill in one answer, install, and come back for the next. A key you have no answer for stays as it is.

## The questions

### What do you track work in

`tracker.kind` takes two answers today. `"none"` means `/work` and `/desk` take a short name for each item, such as `shelf-labels`, and keep the item as a notes file under `<home>/.claude/state/work`. `"ado"` means Azure DevOps, and then `tracker.org` is the organisation's address, `tracker.owner` is the mailbox whose items may be written to, and `tracker.project_team` names, for each project, the team whose sprint an item moves into when its state changes.

No other tracker is read or written. If your items live in GitHub Issues, in Jira or in a text file, leave the kind at `"none"` and put the issue number or its link in the notes file.

### What is production here

List in `production.hosts` every machine where a wrong write would hurt: the database server, the file server, the hypervisor, the box that runs the house. A name is looked for as text anywhere in a command, so `homedb` also matches `homedb.lan`. Nothing resolves a name, so an address or an alias you also type has to be listed beside it, or a command that uses it is not seen.

Two limits are worth knowing before you lean on the list. It is read only inside a `/work` run. A session with no run is you at the keyboard, and a command that names a listed host is not stopped there. The gate was also built around databases, so what it calls a production write is a command that names a listed host and carries a statement or a word that writes, such as delete, update, insert or drop. A destructive shell command sent over `ssh` is not seen. Measured on 2026-12-02 with `homedb`, `nas01`, `pve01` and `192.168.1.20` listed:

| Command | Stops for the typed word |
| --- | --- |
| `sqlcmd -S homedb -Q "DELETE FROM dbo.T"` | Yes |
| `psql -h homedb -c "DROP TABLE t"` | Yes |
| `mysql -h homedb -e "DELETE FROM t"` | Yes |
| `sqlcmd -S 192.168.1.20 -Q "UPDATE t SET a = 1"` | Yes, because the address is listed |
| `sqlcmd -S homedb -Q "SELECT 1"` | No, it is a read |
| `sqlcmd -S otherbox -Q "DELETE FROM dbo.T"` | No, the host is not listed |
| `curl -X DELETE http://nas01/api/share/3` | Yes |
| `rsync -a --delete ./ nas01:/data/` | Yes |
| `kubectl --context pve01 delete pod web` | Yes |
| `ssh root@nas01 "rm -rf /volume1/photos"` | No |
| `scp notes.txt root@nas01:/etc/notes.txt` | No |
| `docker -H ssh://pve01 rm -f web` | No |

A rule the gate cannot hold belongs in `house.md`, as a sentence every agent is told. "What must every agent be told" below is where that goes.

### Is any of it safe to write to

Skip this one unless you keep a SQL catalog, a folder named `_SqlCatalog` with its lookup script, in some checkout. With one, `catalog.repo` names that checkout and `catalog.targets` the servers it covers, and `production.preprod_hosts` names the production hosts where a write to an object no report reads may go ahead without the typed word. `production.always` lists the schemas on a host that are production whatever the catalog says, and `production.refused_schemas` the schemas nobody may declare safe. With no catalog every write to a listed host is a production write, which is the right answer for a home lab.

### Where should the desk keep its files

`desk.root` is the folder the desk keeps its concerns in, and null means `<home>/desk`. The desk keeps that folder as a git repository and commits each concern to it. Give it a private remote named `origin` if you want a copy off the machine, and the desk then pushes after each commit. With no remote it commits and does not push.

### What must every agent be told

`house.md` is the block of rules the desk puts in every brief it writes. Write one rule to a paragraph, each paragraph on one line, as you would say it to someone new: what never to touch, what is read only, what to ask before doing. The starter file holds four lines that begin and end with an at sign. Each one places a generic rule, and the four of them alone are exactly what a machine with no site tells its agents. Put your own paragraphs above, below or between them. Take a marker out when you have written your own version of that rule. The scratchpad rule is added back at the end when it is left out, since a brief without it tells an agent nothing about where its temp files go.

Once the file holds rules of your own, set `desk.house_required` to true. The desk then refuses to write a brief when the file is missing or empty, so an install that lost it stops and says so.

### Do you want the two text checks

`tone.hook` set to true wires the tone lint to run after every Write and Edit. It refuses wording that reads as machine written, a long dash used as punctuation and a paragraph wrapped at a column among them. `commit_text.hook` set to true wires a check of commit and pull request text before the command runs: no co-author line, nothing the tone lint refuses, and one paragraph to a line. The three lists beside them, `tone.strict_repos`, `commit_text.strict_clones` and `commit_text.strict_repo_ids`, name repositories that hold a stricter house format. Leave them empty unless you have one.

### Agents and notes of your own

`agents/recon.md` and `agents/falsifier.md` in the site folder are installed in place of the generic two. Start from the copies in `agents` at the top of this repository if you want versions that know your tools. `reference/` holds notes the skills read when a trigger in their text fires. `/work` looks for `repositories.md`, which says which checkout a piece of work belongs in and how branches are named there, and `salesforce.md`, which it reads before a first `sf` call. A note that is not there is skipped.

## Install it

Run the dry run first. It makes every check, prints what it would do and writes nothing.

```
py -X utf8 <repo>/install.py --site <home>/jebskills-site --dry-run
```

```
py -X utf8 <repo>/install.py --site <home>/jebskills-site
```

The last line of the real run names what the machine now holds, as in `site: tracker none, 4 production host(s), tooling root <repo>`. From then on give `--site` on every run, because a run without it on a machine that has a site is refused. Change the folder you copied and never the installed copy under `<home>/.claude/hooks/work`, install again after each change, and restart any session that was open while you did.

## A filled in example

Every name here is made up. This is `site.json` for a home lab with a database, a file server and a hypervisor, no tracker, and both text checks on.

```json
{
  "tracker": {
    "kind": "none",
    "org": null,
    "owner": null,
    "project_team": {},
    "no_unattended_move": []
  },
  "production": {
    "hosts": ["homedb", "nas01", "pve01", "192.168.1.20"],
    "always": {},
    "preprod_hosts": [],
    "preprod_databases": {},
    "refused_schemas": [],
    "read_helpers": []
  },
  "catalog": {
    "repo": null,
    "targets": [],
    "default_target": null
  },
  "desk": {
    "root": "D:/desk",
    "house_required": true
  },
  "canvas": {
    "shim": null
  },
  "tone": {
    "strict_repos": [],
    "hook": true
  },
  "commit_text": {
    "hook": true,
    "strict_clones": [],
    "strict_repo_ids": []
  }
}
```

And the `house.md` beside it, which covers what the host list cannot.

```
Never delete, move or overwrite anything under the photo share on nas01. Read it as much as you like.

Never stop, restart or remove a virtual machine or a container on pve01 without asking first.

homedb holds the household accounts. Read it with SELECT only, and hand any change back as a script for me to run.

@house-scratchpad@

@house-encoded-commands@

@house-narrow-output@

@house-dry-run@
```

## When something is wrong

Every key in the sections the code knows is checked. A key a section does not take, a value of the wrong type, a blank entry in a list, a section name in the wrong case or a key written twice is refused by the installer with a line that names it, and since every check comes before the first write, a refused run has changed nothing. Fix the file and run the same command again.

A site file that is damaged after it was installed is never read as a machine with no site. The gate refuses and names the file to repair, and running the installer again with `--site` writes it afresh.
