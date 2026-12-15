# jebskills

This repository holds two skills for Claude Code and what they depend on. `/work` takes one item from a written scope through a build to a checked report, behind a command gate that asks for a typed word before anything risky runs. `/desk` plans a day of such work, hands out prompts for separate sessions and checks what comes back. Beside them sit two agent definitions, a tone lint for written text, a script and a command that post a one line note to a work item, and one installer that puts all of it in place.

This file is the install guide. What is in here, and what you type to use each part, is listed next. How the two skills work is in [work/README.md](work/README.md) and [desk/README.md](desk/README.md). [SETUP.md](SETUP.md) is the worksheet for giving a machine of your own a tracker, a list of production hosts and house rules.

## What is in here

| Part | Kind | What you type | What it does |
| --- | --- | --- | --- |
| `work` | Skill | `/work <item>` or `/work <a few words>` | Takes one item from a written scope through a build to a report that a fresh agent has tried to disprove. The item is a work item number with a tracker and a short name without one. |
| `desk` | Skill | `/desk`, `/desk <concern>`, `/desk <item>`, `/desk <a few words>`, `/desk check`, `/desk done <item>`, `/desk preprod <host> <schema> until <date> <note>`, `/desk close` | A foreman for one concern. It plans the work, writes a prompt for each `/work` session and opens it, checks what comes back against data and keeps a status log. It never builds. |
| `desk-board` | Skill | `/desk-board` | Opens the read-only desk board, as a nodeterm web node or in the default browser. |
| `brief` | Skill | `/brief <item>` or `/brief <a few words>` | Drafts a note that explains a piece of work to someone with no technical background, so they can talk it through with the business or decide on it. Only on your word, it creates a "Reply to requester" task under the work item with the note in it, or posts the note as a comment with a mention. |
| `ado-note` | Command | `/ado-note <item> <sentence>` | Posts a one sentence note to a work item you own. With no tracker it says there is nowhere to post and stops. |
| `recon` | Agent | Nothing. A session dispatches it. | A read-only fact finder for the front of a task. |
| `falsifier` | Agent | Nothing. A session dispatches it. | Tries to disprove a build or a claim against data. |
| Command gate | Hooks | `approve`, `approve <item>`, `decline <item>`, `pause`, `release <item>`, each as the whole message | Inside a `/work` run, asks for the typed word before a production write and the other gated classes, refuses a push to a protected branch, and guards its own code and state. |
| Usage guard | Hook | Nothing | Warns when a session's context passes 150,000 tokens, and when the weekly limit reaches 90 percent. |
| Finished toast | Hook | Nothing | Shows a Windows toast when a run this session owns finishes. |
| Tone lint | Hook, off until a site asks for it | Nothing | Refuses written text that reads as machine written. |
| Commit text check | Hook, off until a site asks for it | Nothing | Checks the text of a commit or a pull request before the command runs. |

## What it needs

Windows, Python 3 with the `py` launcher, Git for Windows, and Claude Code. Nothing outside the Python standard library is imported. `pytest` is needed only to run the tests.

In the commands below `<repo>` is the folder you cloned this repository into and `<home>` is your home folder. The installer works from any current directory.

## Install on a machine with no site file

```
py -X utf8 <repo>/install.py
```

Everything goes under `<home>/.claude`. The gate is copied to `hooks/work`: `siteconfig.py`, five modules, the hook scripts in `hooks/work/hooks`, and a `site.json` that holds only an `install` section naming this checkout and the Python the hooks are started with. Seven hook entries are added to `settings.json` beside whatever is already there. Four links are made under `skills`, named `desk`, `desk-board`, `work` and `brief`, each a junction to the folder of that name in this checkout, so the skills run from the clone and a `git pull` updates their text. `recon.md` and `falsifier.md` go to `agents`. `ai_tone.py`, `ai_tone_hook.py` and `ado_note.py` go to `scripts`. `ado-note.md` goes to `commands`.

To see what a run would do before it does anything, add `--dry-run`. It makes every check, prints one line for each item in the future tense and writes nothing.

```
py -X utf8 <repo>/install.py --dry-run
```

The installer makes every check before its first write, so a run that is refused has changed nothing. A file that already holds the right bytes is left alone and reported as current. A file that differs is first copied to `<name>.bak-<date and time>` beside it and then replaced. A settings entry that is already there is recognised by the script it runs and is not added twice. The run ends with one line for each item saying created, current, replaced, linked, relinked or refused, and a second run straight after the first reports that nothing changed. A read-only file that would be replaced is one of the things refused up front. The one thing no check can see is a file another program holds open: such a run stops part way and says so, every file is still wholly old or wholly new, and the same command run again finishes it.

A link is never forced. If one of the four names under `skills` is already a link to this checkout it is left alone. If it is a real folder or a file the run is refused and nothing is removed, with or without any flag. If it is a junction or a symbolic link that points somewhere else, the run is refused unless you add `--relink`, which removes the link itself, never the folder it points at, and makes a new one to this checkout.

## What a machine with no site file gets

A machine with no site has no tracker. `/work` then takes a short name for the item in place of a work item number and keeps the item as a notes file under `<home>/.claude/state/work`, and the note script and the `/ado-note` command say there is nowhere to post and stop.

It has no production hosts, so no command is treated as a production write because of the host it names, and it has no catalog, so a question about who reads a database object is answered as not measured. The command gate still protects what belongs to the machine itself: its own code in this checkout and under `hooks/work`, the settings file and the state folder, along with the other classes of action it asks a typed word for. [work/README.md](work/README.md) has the list.

It has no canvas unless nodeterm is installed. The desk looks for nodeterm's shim under the roaming application data folder, uses it when it is there, and otherwise prints its prompts for you to paste. The desk keeps its files in `<home>/desk` unless the `DESK_ROOT` environment variable names another folder.

Neither of the two optional hooks is wired: the tone lint does not run after file writes, and the commit and pull request text check does not run before shell commands. Both files are installed and can be turned on from a site file.

## Install with a site folder

A site folder holds what one machine or one employer adds: the tracker, the production hosts, the catalog and house rules. It lives outside this repository, in whatever repository or folder suits it, and is handed to the installer by path. `site-template` in this repository is a starter to copy, with every key present and nothing filled in, and [SETUP.md](SETUP.md) walks through filling it in.

```
py -X utf8 <repo>/install.py --site <site folder>
```

The folder must hold `site.json`. The installer adds the `install` section to it and writes the result to `hooks/work/site.json`. Everything else in the folder is copied to `hooks/work/site`, and three names there mean something. `house.md` is the house rules the desk adds to every brief it writes. `agents/recon.md` and `agents/falsifier.md`, when present, are installed in place of the generic agent definitions. `reference/` holds notes the skill text points a session at. Files named `site.<anything>.additions.json` are notes for whoever keeps the folder and are not installed.

Once a machine has a site, run the installer with `--site` every time. A run with no `--site` on a machine whose site file holds more than the `install` section is refused, because it would replace the site with one that names no production hosts. A run with no `--site` over an installed gate that has no site file at all, which is what a gate from before site files looks like, is refused for the same reason, until `--site` gives the machine its site or `--no-site` says it has none. A real install is also refused from a linked git worktree, since the folder the installer stands in is recorded as the gate's own source; run it from the main checkout.

A damaged site file is never read as a machine with no site. The gate refuses and says which file to repair, and the other hooks say what is wrong and step aside. Running the installer again with `--site` writes the file afresh.

### The keys in site.json

Every key is optional. The third column is what the code uses when the key is missing, which is also what a machine with no site file has.

| Key | Holds | With no site | What it decides |
| --- | --- | --- | --- |
| `tracker.kind` | text | `"none"` | The kind of tracker. `"ado"`, Azure DevOps, is the only kind the code reads and writes. Anything else means no tracker. |
| `tracker.org` | text or null | null | The address of the tracker's organisation. Work items, branch policies and the note script are read and written there. |
| `tracker.owner` | text or null | null | The mailbox whose work items may be written to. An item assigned to anyone else is never commented on. |
| `tracker.project_team` | object of text | `{}` | For each tracker project, the team whose current sprint an item is moved into when its state changes. An item in a project that is not listed is never moved. |
| `tracker.no_unattended_move` | list of text | `[]` | The projects where a state change reaches people outside the team, so a run with nobody watching may not make one. |
| `production.hosts` | list of text | `[]` | The production hosts. A name is looked for as text anywhere in a command, so a short name also matches the full one. A write to one of them needs a typed word. |
| `production.always` | object of lists | `{}` | For a host, the schemas that are production whatever the catalog says about their readers. |
| `production.preprod_hosts` | list of text | `[]` | The production hosts where a write can be shown to be pre-production, by a catalog lookup that finds no report reading the object or by a declaration the desk makes. |
| `production.preprod_databases` | object of text | `{}` | For each of those hosts, the database the lookup is asked about. A host that is not named is taken to hold a database of its own name. |
| `production.refused_schemas` | list of text | `[]` | The schemas a pre-production declaration is refused for. |
| `production.read_helpers` | list of text | `[]` | The absolute paths of committed query helpers whose own guard refuses anything but one SELECT. A command that runs one is classed by its own words, and the helper's source, which names the hosts and the verbs it refuses, is not read. The same file in another worktree of the same repository counts too, but only while every listed helper of that repository is tracked and unchanged in its own checkout and the copy beside it is the same byte for byte. A file of the same name anywhere else is read like any other script. |
| `catalog.repo` | text or null | null | The checkout that holds the SQL catalog, a folder named `_SqlCatalog` with its lookup script. With none, who reads an object is not measured. |
| `catalog.targets` | list of text | `[]` | The catalog targets a lookup may name. |
| `catalog.default_target` | text or null | null | The target the desk's impact column uses when a caller names none. |
| `desk.root` | text or null | null, which means `<home>/desk` | Where the desk keeps its concerns. The `DESK_ROOT` environment variable wins over it. |
| `desk.house_required` | true or false | false | Says this site has house rules. The desk then refuses to write a brief when `house.md` is missing or empty. |
| `canvas.shim` | text or null | null, which means nodeterm's own shim when it is installed | The path of the nodeterm canvas shim. |
| `tone.strict_repos` | list of text | `[]` | The folder names of the repositories where the tone lint also applies its stricter rules for comments and short documents. |
| `tone.hook` | true or false | not set | When true the installer wires the tone lint to run after every Write, Edit and NotebookEdit. |
| `commit_text.hook` | true or false | not set | When true the installer wires the commit and pull request text check to run before every Bash command. |
| `commit_text.strict_clones` | list of text | `[]` | The clones whose commits and pull requests get the stricter rules. The folder name of each is also taken as its repository's name, in an origin that ends in `/_git/<name>` and in a `--repository` argument. |
| `commit_text.strict_repo_ids` | list of text | `[]` | The repository ids a pull request command may name with `--repository`, listed in the same order as the clones. |
| `install.tooling_root` | text | written by the installer | The folder that holds `desk` and `work`, which the gate protects as its own source. Leave it out of a site folder. |
| `install.tooling_is_checkout` | true or false | written by the installer | Whether that folder is itself a git checkout. When it is, the gate also protects `work` and `desk` in a worktree of it: a folder whose name starts with the checkout's name and a hyphen or a dot, or a linked worktree under any name, known by the `.git` file that points back into this checkout. Leave it out of a site folder. |
| `install.python` | text | written by the installer | The Python the hook commands are started with. Leave it out of a site folder. |
| `install.claude_image` | text or null | not set, which means `<home>/.local/bin/claude.exe` | The program a Claude session runs as, which is how the gate tells a session from a run it started. The installer writes it only when that standard file is missing and the shell finds a `claude` that is an `.exe` file somewhere else. Set it in a site folder only for a program the shell does not find; until it names the program, the desk on such a machine is refused as if it were a run. |

A site may add sections of its own. A section the code does not know is carried into the installed file as it is. Inside the sections in the table every key is checked, so a key the section does not take, a value of the wrong type, a blank entry in a list, a section name in the wrong case or a key written twice is refused and never read as a setting that was left out.

### An example

Every value here is made up.

```json
{
  "tracker": {
    "kind": "ado",
    "org": "https://dev.example.com/exampleorg/",
    "owner": "pat@example.com",
    "project_team": {"Widgets": "Widgets Team"},
    "no_unattended_move": ["Billing"]
  },
  "production": {
    "hosts": ["sql01.example.com", "warehouse.example.com"],
    "always": {"warehouse.example.com": ["finance"]},
    "preprod_hosts": ["warehouse.example.com"],
    "preprod_databases": {"warehouse.example.com": "warehouse"},
    "refused_schemas": ["finance"],
    "read_helpers": ["D:/src/reports/tools/sqlread.py"]
  },
  "catalog": {
    "repo": "D:/src/reports",
    "targets": ["sql01", "warehouse"],
    "default_target": "warehouse"
  },
  "desk": {
    "root": "D:/desk",
    "house_required": true
  },
  "tone": {
    "strict_repos": ["widgets"],
    "hook": true
  },
  "commit_text": {
    "hook": true,
    "strict_clones": ["D:/src/widgets"],
    "strict_repo_ids": ["00000000-0000-0000-0000-000000000000"]
  }
}
```

## Updating

Pull, then run the installer again with the same arguments as before.

```
git -C <repo> pull
py -X utf8 <repo>/install.py --site <site folder>
```

Leave `--site` off on a machine that has no site. The skill text is read through the links and is current as soon as the pull finishes. The gate, the scripts, the agents and the command are copies, and the second command is what refreshes them. Only what changed is written, each replaced file leaves a dated backup beside it, and the settings file is not touched when its entries are already right. Restart any session that was open during the update, so that every session runs the same hooks.

## Running the tests

There are five pytest suites and the tone lint's own test script. Run each one by itself, never as one `pytest` from the top of the repository, because two of the suites are packages with the same name.

```
py -X utf8 -m pytest <repo>/tests -q -p no:cacheprovider
```

```
py -X utf8 -m pytest <repo>/work/tests -q -p no:cacheprovider
```

```
py -X utf8 -m pytest <repo>/desk/tests -q -p no:cacheprovider
```

```
py -X utf8 -m pytest <repo>/scripts/tests -q -p no:cacheprovider
```

```
py -X utf8 -m pytest <repo>/brief/tests -q -p no:cacheprovider
```

```
py -X utf8 -I <repo>/scripts/ai_tone_test.py
```

The first covers the installer and takes about a minute. The work and desk suites take several minutes each. No suite reads the real home folder, an installed site file or the real state folder. Each pins a fixture site before anything is imported, and the installer refuses to run from a test without `--home`.

## Removing it

Nothing here installs a service or changes anything outside `<home>/.claude`, so removal is deleting what the installer made.

Remove the four links under `<home>/.claude/skills`, named `desk`, `desk-board`, `work` and `brief`. They are junctions, so remove the link and not what is behind it: `rmdir` in a command prompt takes a junction away and leaves the checkout alone.

Open `<home>/.claude/settings.json` and take out the hook entries whose command runs a script under `hooks/work/hooks`: `gate_production.py` under `PreToolUse`, `gate_prompt.py` and `usage_guard.py` under `UserPromptSubmit`, `usage_guard.py` under `PostToolUse`, `gate_stop.py` and `notify_finished.py` under `Stop`, and `sweep_session.py` under `SessionEnd`. On a machine whose site asked for them, also take out `gate_commit_pr_text.py` under `PreToolUse` and the entry under `PostToolUse` that runs `scripts/ai_tone_hook.py`. Do this before deleting the files, since an entry that points at a missing script fails on every call.

Then delete `<home>/.claude/hooks/work`, which holds the gate, the site file and the copy of the site folder, and `<home>/.claude/state/work`, which holds run records, approvals and notes files. Delete `recon.md` and `falsifier.md` from `agents`, the three scripts from `scripts`, and `ado-note.md` from `commands`. The desk's own files are in `<home>/desk`, or wherever `desk.root` pointed, and are yours to keep or delete. Any `.bak-` file left beside a replaced file can go at any time.
