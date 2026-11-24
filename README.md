# code-agent-memory-mirror

Make your coding agents (Claude Code and OpenAI Codex) work with the same context everywhere: on each
of your machines and in vendor-hosted cloud sessions. Your user instructions, personal skills, agent
memory and per-project environment settings live in one private git repo that you own, and a small
program mirrors it into each agent's home folder.

Why: a cloud agent session starts on a fresh machine with only the project clone. Everything that
normally lives in your home folder (`~/.claude`, `~/.codex`, `~/.agents`) is missing there, and
memory written on one machine never reaches the others. This plugin carries it.

## The three parts

1. **The store**: a git repo you choose and own (keep it private). Data only: `AGENTS.md` (your
   instructions), `skills/`, `memory/<project>/`, and `projects/<project>/env.json` plus generated
   cloud settings. Layout: [plugin/docs/store-layout.md](plugin/docs/store-layout.md).
2. **The program**, `agent-mirror` (this repo, `plugin/`): links the store into each agent's home
   folder, syncs it with git, moves bulk untracked files through a "box", renders cloud environment
   settings, and probes a cloud machine. Python 3.8+ standard library only; no bash needed.
3. **The plugin skills** (`plugin/skills/`): workflows for an agent, such as curating the store, joining a
   machine, and the end-of-day wrap-up. `agent-mirror install` makes them available in Claude Code as
   `/agent-mirror:<skill>`.

Your project repos are never changed and never point at the store. Links only ever point from a home
folder into the store, except one: the plugin link `~/.claude/skills/agent-mirror` points at the
`plugin/` folder of the agent-mirror checkout that made it (see "End of day on your own machine").

## Quick start (Linux, macOS)

```bash
# 1. get the program somewhere stable and put it on PATH
git clone https://github.com/moodykong/code-agent-memory-mirror ~/code-agent-memory-mirror
mkdir -p ~/.local/bin
ln -s ~/code-agent-memory-mirror/plugin/bin/agent-mirror ~/.local/bin/agent-mirror

# 2. make the store (first create an empty PRIVATE repo for it on your git host)
agent-mirror init-store ~/agent-store --remote git@github.com:you/agent-store.git --commit
git -C ~/agent-store push -u origin main

# 3. compare this machine with the store, unit by unit (read-only)
agent-mirror plan --project my-project --project-path ~/code/my-project

# 4a. a fresh machine (plan says "fresh: yes"): link everything
agent-mirror install --project my-project --project-path ~/code/my-project

# 4b. a lived-in machine (its own instructions, skills, memory): choose, then apply
agent-mirror plan --json --project my-project --project-path ~/code/my-project > plan.json
#     write choices.json, for example {"skill:my-draft": "adopt", "memory:my-project": "merge"}
agent-mirror apply --dry-run --choices choices.json --project my-project --project-path ~/code/my-project
agent-mirror apply --choices choices.json --project my-project --project-path ~/code/my-project

# 5. keep it in sync
agent-mirror hooks install     # Claude Code: session start, memory write and session end hooks
agent-mirror timer install     # optional: sync every 30 minutes
agent-mirror doctor            # what is linked, what is not
```

`plan` compares each unit on its own: the instruction file per agent, each skill, each project's Claude
memory folder and each project's box. A unit only this machine has is `first-setup` (adopt it into the
store), one only the store has is `join` (link it), one both have with different content is `reconcile`
(you choose), and identical or already linked units need nothing. `install` applies only what needs no
decision and lists the rest; `apply` takes your choices from a JSON file. Nothing is replaced without a
backup, and nothing is copied into the store before the secret scan passed. The table, the actions and
the JSON: [plugin/docs/reconciliation.md](plugin/docs/reconciliation.md).

On another machine, see "Join a second machine" below. To undo everything: `agent-mirror hooks uninstall`, `agent-mirror timer
uninstall` and `agent-mirror uninstall` (it puts back whatever the links replaced).

Windows (UNVERIFIED): clone the repo, add `...\code-agent-memory-mirror\plugin\bin` to `PATH` (it holds
`agent-mirror.cmd`), and use the same commands. Clone the store and agent-mirror from a normal (not
elevated) shell: git refuses folders owned by Administrators when it runs without elevation, and
agent-mirror then prints the `git config --global --add safe.directory ...` line to run. With the Microsoft
Store Python, files under AppData land in that Python's package folder; agent-mirror prints where. See
[plugin/docs/platforms.md](plugin/docs/platforms.md).

Cloud sessions: write `projects/my-project/env.json` in the store (start from
`projects/_example/env.json`), run `agent-mirror cloud render --project my-project`, and follow the
README it writes under `projects/my-project/cloud/`. The setup script is pasted once per environment
(with a read-only store token); later changes to env.json or to the pinned agent-mirror version reach the
cloud machine at the next session start. Select the store repo next to the project in every session.
For Claude, the values to paste include `CLAUDE_CODE_DISABLE_AUTO_MEMORY=0` (not a secret): Claude Code keeps its
auto memory off in hosted sessions, and this turns it on, so it loads and maintains the project's memory through the
link made during setup. Where it does not load it, a cloud session start prints the index into the session (see
"The memory index on cloud machines" in [plugin/docs/platforms.md](plugin/docs/platforms.md)).

The plugin is named `agent-mirror` (the repository keeps its name). `agent-mirror install` links it into
Claude Code (see "End of day on your own machine"); that link is the way on a machine with the program, so
remove a copy installed from the marketplace there (what Claude Code does with two copies of one plugin is
UNVERIFIED). Without the program, install it from the marketplace:
`/plugin install agent-mirror --marketplace moodykong/code-agent-memory-mirror` (Claude Code 2.1.275 or later),
or `/plugin marketplace add moodykong/code-agent-memory-mirror` and then
`/plugin install agent-mirror@code-agent-memory-mirror`. The Codex manifest is
`plugin/.codex-plugin/plugin.json`, with the same name; agent-mirror makes no link for Codex. Installing
the plugin does not register any hooks by itself: hooks commit and push your store, so they start only when
you run `agent-mirror hooks install` (which is also what the cloud setup scripts do).

## Join a second machine

The store carries everything a machine needs to know, including a declarative runbook for each cloud
environment, but never secret values. On a second machine:

```bash
git clone https://github.com/moodykong/code-agent-memory-mirror ~/code-agent-memory-mirror
ln -s ~/code-agent-memory-mirror/plugin/bin/agent-mirror ~/.local/bin/agent-mirror
git clone git@github.com:you/agent-store.git ~/agent-store
agent-mirror init-store ~/agent-store --adopt          # writes the user config on this machine
agent-mirror plan                                      # what this machine has, unit by unit
agent-mirror install                                   # fresh machine: link what needs no decision
agent-mirror apply --choices choices.json              # lived-in machine: apply your choices
agent-mirror cloud secrets --project my-project --check # which values this machine can produce
agent-mirror cloud runbook --project my-project         # the steps to set up the cloud environment
```

`cloud secrets --check` names each value's recipe (an rclone remote, an owner-only local file, the
environment, a key vault, a constant, or something only you can create) and says what this machine still
needs. `cloud secrets --out FILE` then writes the values to an owner-only file outside any repo, to paste
on the vendor's settings page.

## End of day on your own machine

A developer machine has no stop hook, so nothing asks about the files a day of work left outside git and
the box. Before you leave, in Claude Code, in the project:

```
/agent-mirror:wrap-up
/agent-mirror:wrap-up preview        # changes nothing, says what it would do ("dry run" works too)
```

The skill runs `agent-mirror box unsent` for the current project and decides each listed file by the keep
and leave rules (see "The box"): what is worth keeping goes to the box (`box send` with a label and a note),
the rest is declared disposable (`box skip` with a reason). It commits small files that belong in git by the
project's own commit rules and never pushes those commits unless your instructions say so, pushes the shared
folders this machine owns when they changed (`box push --only`), runs `agent-mirror sync`, and ends with a
short list: sent, skipped, committed, pushed, left as it is. It asks before an upload above 1 GiB, and it never
deletes files or changes who owns a box folder.

The plugin skills reach Claude Code through one link: `agent-mirror install` (and `apply`) links
`~/.claude/skills/agent-mirror` to the `plugin/` folder of this checkout. Claude Code loads such a folder as a
skills-directory plugin (`agent-mirror@skills-dir` in `claude plugin list`), named by its manifest, so each skill
in `plugin/skills/` is `/agent-mirror:<skill>`, from the next session on, always at the version of the program
that made the link. `agent-mirror doctor` and `plan` show the link; on a machine set up before 0.5.9, run
`agent-mirror install` once. Something else at that path (a folder, another link, a store skill named
`agent-mirror`) is never replaced: `doctor` says what is there and what to do. `uninstall` removes the link.
Cloud machines get it from `cloud bootstrap`, and a cloud session start adds it to a machine built before it
existed. Codex has no plugin link.

## Commands

| Command | What it does |
| --- | --- |
| `detect` | print the runtime: `claude-local`, `claude-cloud`, `codex-local`, `codex-cloud` or `unknown` |
| `init-store PATH [--remote URL] [--adopt] [--commit]` | make a store from the template (git init), or adopt an existing store folder; writes the user config |
| `plan [--agents claude,codex] [--project NAME --project-path PATH]... [--json]` | compare this machine with the store unit by unit: `first-setup`, `join`, `reconcile`, `identical`, `nothing`, `linked`; read-only |
| `apply [--choices FILE] [--only UNIT_ID ...] [--yes-defaults] [--dry-run]` | apply one action per unit (from the choices file, a recorded choice, or the default); units that need a choice wait |
| `install [--agents claude,codex] [--project NAME --project-path PATH] [--memory-dir PATH] [--strict]` | for a fresh machine: apply every unit that needs no decision and list the rest (`--strict`: exit 4, change nothing, when the machine is not fresh); for Claude also the plugin link (`apply` makes it too) |
| `machine [--name NAME]` | show this machine's id, name and recorded choices, or set its name |
| `uninstall` | remove the links into the store and the plugin link, and restore the backups |
| `doctor` | runtime (on a cloud runtime also whether Claude Code's auto memory is forced on), config, store state, every expected link (and the plugin link), the size of each memory index (a `PROBLEM` line, with its three longest lines, for an index over Claude Code's loader limits), hooks, tools, box settings |
| `session-start [--repair-timeout 900] [--box-timeout 20] [--push-check-timeout 5] [--no-memory-index]` | pull the store; on a cloud runtime also update agent-mirror to the pinned ref, repair setup drift (run the setup steps again when the store changed them, add agent-mirror hooks the machine lacks, and for Claude the plugin link and the memory links of the setup), dependency sync, project start commands, install and companion repo links; record the session baseline in each project clone that has a box (what `box unsent` counts from); print the memory index path; on a cloud runtime print each project's memory index itself in a delimited block where Claude Code's auto memory does not load it (with `CLAUDE_CODE_DISABLE_AUTO_MEMORY=0` in the environment and the link in place before the session, one line instead), right after the project discovery and before the setup work (shortened to fit, never a memory file's body; store.json `cloud.print_memory_index` `"auto"`, `true` or `false`, and `--no-memory-index`), and at the end list each project's newest box sessions with their notes and the shared folders that have notes, all within the hook output limit; on a developer machine print one line per project whose box folders owned by this machine changed since its last push (offline); record each step's time and status in `<cache>/session-start.jsonl` |
| `sync [--message MSG]` | adopt stray memory files (for projects this machine linked), secret scan, commit, `pull --rebase`, push (never force); on a developer machine one warning line when a memory index is over Claude Code's loader limits (it never stops the sync) |
| `probe [--tcp HOST:PORT] [--url URL]`, `probe --full` | reachability and machine checks (on a cloud runtime also whether Claude Code's auto memory is forced on), and the last session-start's step times; `--full` is the long first-session report |
| `hook memory-write`, `hook stop-check [--time-limit 8]` | hook handlers: `memory-write` runs `sync` when the file just written is a store memory, skill or instruction file; `stop-check` (cloud runtimes only, silent elsewhere) asks the agent to send or leave behind the files `box unsent` lists for the box before the turn ends (small untracked files are left to git) and logs each run in `<cache>/stop-check.log`; both always exit 0 |
| `hooks install\|uninstall\|status [--agent claude]` | add or remove the Claude Code hooks in its user settings, keeping everything else: three on a developer machine, four on a cloud runtime (plus the Stop hook) |
| `timer install\|uninstall\|status [--minutes 30]` | periodic `sync`: systemd user timer, launchd agent or Windows scheduled task |
| `box push [--only FOLDER]... [--take-over [FOLDER]]... [--delete]` | upload the box folders this machine owns or claims; folders another machine owns are skipped with a note (same or different here) |
| `box owners [--json]`, `box release FOLDER...` | list every folder of the box with its owning machine, its note and how the local copy compares (`--json` also gives its file count and size here; read-only); give up folders this machine owns (no data deleted) |
| `box note FOLDER TEXT`, `box note FOLDER --clear` | developer machines: the folder's owning machine sets or clears a one-line note on a shared folder (in `_owners.json`; `box owners`, `box ls` and a cloud session start show it) |
| `box index`, `box fetch PATH [--all]` | list the shared tree into the store (with owners and a session summary), fetch on demand; Azure blob storage or any rclone remote |
| `box send PATH [--note TEXT] [--archive] [--label TEXT] [--new-session]` | upload results into this session's own namespace on the sessions side, recorded in its manifest with the note (what the files are and why; required on a cloud runtime); PATH is relative to the project folder, else to the current folder, and a file outside the project is sent under its file name |
| `box sessions [--json] [--limit N]`, `box fetch --session ID [PATH] [--into DIR]` | list what earlier sessions produced, newest first, with their notes; print a session's notes and download its files (by id, unique start of the id, or label) into `_sessions/<id>/`; any runtime |
| `box promote --session ID PATH [--as FOLDER]`, `box prune [--older-than DAYS] [--session ID]... [--keep-promoted] [--yes]` | developer machines: copy a session's file or folder into the shared tree, owned by this machine; delete old session namespaces (lists first, needs `--yes`) |
| `box candidates [--json] [--min-bytes N]` | list the project's untracked and ignored entries with sizes and a kind guess, to choose what goes in the box; read-only |
| `box unsent [--all] [--json] [--check] [--time-limit 5]` | list the files of the clone that this session made or changed and that are in no git commit and not in the box: those for the box (large, binary, many small files, or ignored by git) grouped by top-level folder, largest first, then one line for the small untracked files left to git (`--all` lists them); offline and read-only; `--check` exits 3 when something is for the box (or the check could not finish) |
| `box skip PATH... --reason TEXT [--label TEXT]` | declare files or folders of the clone disposable for this session: recorded locally (so `box unsent` leaves them out) and in the session manifest on the box, so later sessions see what was left behind and why |
| `box ls [PATH]`, `box status`, `box evict PATH` | browse the box offline, see what was fetched here, delete fetched copies to free disk |
| `box receive [--into DIR]` | download every session not received yet, one folder per session (developer machine) |
| `box mount\|unmount [--cache-max-size 10G]` | rclone: mount the shared side read-only with a capped cache (needs FUSE) |
| `box rclone-env --remote NAME [--out FILE]` | turn a local rclone remote into `RCLONE_CONFIG_*` variables for a cloud machine |
| `cloud render --project NAME [--vendor claude\|codex\|all]` | write paste-ready setup scripts (fixed bootstraps: paste once per environment), host list, variable names, `runbook.json` and steps for Claude cloud and Codex cloud into the store |
| `cloud bootstrap --project NAME --vendor claude\|codex [--note FILE]` | run by the setup script on a cloud machine: the project's companion repos, Python and `setup_commands` from env.json on the store's default branch, then links and hooks, and (Claude) the memory links for the folders a session is expected to start in; records a stamp for the drift repair at session start |
| `cloud secrets --project NAME [--vendor claude\|codex] (--check \| --out FILE [--replace])` | produce the environment's values on this machine from the recipes in env.json; never prints a value |
| `cloud runbook --project NAME [--vendor V] [--json]` | print the setup steps for a person, or the runbook JSON |
| `review [list \| show BRANCH \| accept BRANCH [--paths ...] \| discard BRANCH]` | handle inbox branches pushed by cloud sessions (developer machines only) |
| `clip copy FILE [--secret]`, `clip check [--secret]`, `clip clear` | put text on the clipboard and check it without printing secrets |
| `debug paths` | print every home-like location agent-mirror resolves, as JSON (see `AGENT_MIRROR_HOME` in plugin/docs/platforms.md) |

A session may run inside one clone or in a folder above several clones: `session-start`, `doctor` and
`probe` scan child folders for git repos and set up every repo whose origin matches a project in the
store; other repos are listed and left alone (details in
[plugin/docs/project-config.md](plugin/docs/project-config.md)).

The store is found from `--store PATH`, then `AGENT_MIRROR_STORE`, then the user config file
(`${XDG_CONFIG_HOME:-~/.config}/agent-mirror/config.json`; Windows `%APPDATA%\agent-mirror\config.json`).
Commands that change things take `--dry-run`. Every git or network call has a timeout, and a failed
network step warns and carries on. `agent-mirror <command> -h` shows every option.

## The runtimes

| Runtime | How it is detected | What `session-start` does |
| --- | --- | --- |
| any | `AGENT_RUNTIME` is set to a runtime name | as for that runtime |
| `claude-cloud` | `CLAUDE_CODE_REMOTE=true` | pull the store, dependency sync, start commands, install for Claude, print each project's memory index |
| `claude-local` | `CLAUDECODE` is set | pull the store only |
| `codex-local` | `CODEX_THREAD_ID`, `CODEX_SESSION_ID` or `CODEX_CI` is set | pull the store only |
| `codex-cloud` | `AGENT_RUNTIME=codex-cloud` (set on the Codex environment page) | pull the store, dependency sync, start commands, install for Codex, print each project's memory index |
| `unknown` | none of the above | pull the store only |

## The box

Untracked project files (results, slides, figures) do not travel with a git clone. The box carries
them, on two sides:

- **Shared**: one tree of durable files. Developer machines upload it (`box push`), each the folders it
  owns, and every machine and session reads it (`box index`, `box ls`, `box fetch`). Cloud sessions never
  write it.
- **Sessions**: one namespace per session. `box send` uploads into the namespace of the session it runs
  in (with `--label` to name it). Every machine and later session lists them (`box sessions`) and fetches
  them (`box fetch --session`), so session C can use what sessions A and B produced. A developer machine
  copies what is worth keeping into the shared tree (`box promote`) and deletes old sessions
  (`box prune`).

Names and sizes do not say what a file is for, so both sides carry short notes. `box send --note TEXT`
records what the files are, why they were made and what to do next in the session manifest (a cloud
session must give one); the owning machine of a shared folder describes it with `box note FOLDER TEXT`.
`box sessions`, `box fetch --session`, `box owners` and `box ls` show them, and every cloud session start
lists the newest sessions of each project with their notes. A rule worth adding to your instructions
file: "a cloud agent gives a note with every `box send` and reads the notes (`box sessions`, `box ls`)
before using files from the box". Details: "Notes" in [plugin/docs/project-config.md](plugin/docs/project-config.md).

A cloud machine is thrown away after the session, so a file the session made and never sent is lost.
`box unsent` lists the files of the clone that this session made or changed (since the baseline
`session-start` records) and that are in no git commit and not in the box, in two classes. Small untracked
files are left to git: they are committed as usual (on Claude Code on the web the vendor's own stop hook asks
for that). Files for the box are those git should not hold: large or binary outputs (above 1 MiB, or binary
above 100 KiB), many small files of one top-level folder (above 20 MiB in all), and anything git ignores (the
three limits are optional `box` keys). For each file for the box the agent either sends it (`box send PATH
--label NAME --note "what, why, what next"`) or declares it disposable (`box skip PATH... --reason TEXT`,
recorded in the session manifest so later sessions see what was left behind and why). On a Claude cloud
machine a Stop hook runs the same check when the agent ends its turn and asks it to do one or the other for
the files for the box only, once per new set of them (Codex has no such hook: its instructions say to run
`box unsent`); there, a send or a skip also adds the path to the clone's local git exclude file, so that a
hook asking to commit untracked files leaves it alone. On a developer machine, `session-start` prints one line
when box folders this machine owns changed since its last push. The rule for your instructions file (the
template `AGENTS.md` has it):

```
- Before finishing a cloud session, run `agent-mirror box unsent`. Small new files that belong in git are
  committed as usual. Large or binary outputs, and anything in a git-ignored output folder, go to the box
  with `agent-mirror box send PATH --label NAME --note "what, why, what next"`, or are declared disposable
  with `agent-mirror box skip PATH... --reason "why it can go"`; `box unsent` shows which is which.
- KEEP results that took real time or money to produce, analysis outputs, generated reports and figures,
  anything a later session would otherwise have to redo. LEAVE caches, anything rebuildable in minutes,
  files already in git, secrets and env files.
```

Details: "Unsent files" in [plugin/docs/project-config.md](plugin/docs/project-config.md).

The older names of the two sides, inbound and outbound, still work in the config.
Backends: `azure-blob` (through the Azure CLI, Azure AD sign-in only) and `rclone` (OneDrive, S3,
Google Drive and many more).

Retrieval is on demand, because a cloud machine has little disk: agents browse the box offline with
`box ls`, fetch only what the task needs, and every fetch refuses to leave less than
`box.min_free_bytes` (default 2 GiB) free. `box status` and `box evict` manage what was fetched.
Folders with very many small files can travel as one bundle each (`box.archives`, for example `ws-*` or
`decompile/project*`), with large files kept out of the bundle and fetched only when named. Each archived
folder and each include folder is owned by one machine (`<shared>/_owners.json`), so a project split
across two machines can share one box: each machine pushes its own folders and `box owners` shows who has
what. Settings and rules: [plugin/docs/project-config.md](plugin/docs/project-config.md) and "Folder
owners" in [plugin/docs/reconciliation.md](plugin/docs/reconciliation.md).

## Safety rules

- Never put a secret value in the store. Project config holds environment variable NAMES only; values
  go on the vendor's settings page or in your own environment.
- `sync` scans changed files for key-shaped strings and refuses to commit if it finds any. It prints
  file and pattern names only, never the matched text.
- Links only point from a home folder into the store. `install` refuses a link whose target is outside
  the store, a link that would sit inside the store, and link loops. The one exception is the plugin link
  (`~/.claude/skills/agent-mirror` to the program's own `plugin/` folder): it is a link, never a copy, and it
  never replaces anything agent-mirror did not make. `init-store` refuses a store inside
  a project repo, inside this program, or inside an agent home folder.
- Nothing is deleted without a backup: anything a link replaces is moved to
  `~/.agent-mirror-backups/<timestamp>/` with a manifest that `uninstall` uses to put it back.
- Nothing on a lived-in machine is replaced without a decision: `install` and `apply` only touch units
  that need none (`join`, `identical`, a legacy whole-folder link) unless you chose an action. A whole
  skills folder is never replaced by one link; skills are linked one by one.
- Before machine content is copied into the store (`adopt`, memory `merge`), the secret scan runs on it;
  a hit refuses that unit and names the file and pattern only. Cloud sessions never adopt.
- Each folder of the shared tree has one owning machine (`_owners.json` on the shared side): `box push` claims
  folders nobody owns and never uploads a folder another machine owns, unless you run
  `box push --take-over FOLDER`. A machine whose box role is `reader` or `none` never pushes. The remote has
  no locking, so every change to `_owners.json` is read back and checked, and retried or refused clearly.
- Never force push to the main branch. A rebase conflict is aborted and the local commit is kept.
- Cloud sessions push to an inbox branch, never to the main branch (`"cloud_push": "inbox"` in store.json,
  the default). A developer machine's `sync` applies memory from those branches automatically and holds
  every other change (instructions, skills, project settings, runbooks) for `agent-mirror review`. Why: a
  cloud session must not be able to change the instructions or runbooks that a local agent with real
  credentials will follow. The cost: memory written in one cloud session reaches other machines only after
  a developer machine syncs. The store token in a cloud setup script only needs read access; the inbox
  branch is pushed through the vendor's GitHub access for the repos selected in the session.
- Project config names where each secret comes from (fixed recipe types only; a recipe never runs a
  command from the store), never the value. `cloud secrets --out` and `box rclone-env --out` write owner-only files and
  refuse paths inside the store or any git work tree.
- The box never deletes remote files unless you pass `--delete` (shared tree) or `box prune --yes`
  (session namespaces only), never overwrites local files on a local runtime, refuses `box push`,
  `box promote`, `box prune`, `box receive` and `box note` on a cloud runtime, and refuses `.env` files.
  `box send` writes only into the session's own namespace. The session manifest never holds environment
  values or absolute paths, and a note that looks like it holds a secret is refused (the message names the
  pattern, never the text).
  `box evict` deletes only files recorded as fetched from the box and unchanged since, and only on a
  cloud runtime unless you pass `--force`. `box rclone-env` never prints a secret value.
- The Stop hook (`hook stop-check`) is installed on cloud runtimes only and does nothing anywhere else. It
  reads only git and local files, never prints file contents, and never blocks on an error, on input it
  cannot read, or when its check runs out of time (8 s); it blocks at most once per new set of files for the
  box and at most 3 times a session, and keeps only short digests of the file names it blocked on. Its log
  (`<cache>/stop-check.log`) holds counts and decisions, never file names. The lines `box send` and `box skip`
  add to a clone's `.git/info/exclude` on a cloud machine stay on that machine and are never committed.
- `--dry-run` shows the exact commands, with secret values replaced by `***`.
- `cloud render` writes a placeholder (`<STORE_REPO_TOKEN>`) where a token goes and drops any
  credentials found in the store's remote URL.
- On a cloud machine, `cloud bootstrap` and the drift repair run the project's `setup_commands` as root.
  They read env.json and store.json only from the store's default branch (with `git show`, never the
  working tree) and refuse a checkout on an inbox branch; a developer sync never applies those files from
  an inbox branch. The step log and the setup note hold step names, times and exit status, never output.

## Platform status

| | Linux (including WSL 2) | macOS | Windows |
| --- | --- | --- | --- |
| Status | verified (tests pass on Python 3.9 and 3.10) | UNVERIFIED | test suite passes natively (Python 3.11, Windows 11); see plugin/docs/platforms.md for what remains UNVERIFIED |
| Links | symlinks | symlinks | symlink, else junction (folders) or managed copy (files) |
| Periodic sync | systemd user timer | launchd agent | schtasks |
| Launcher | `plugin/bin/agent-mirror` | `plugin/bin/agent-mirror` | `plugin/bin/agent-mirror.cmd` |
| `box mount` | FUSE (`fuse3`); UNVERIFIED on cloud machines | macFUSE, UNVERIFIED | WinFsp, UNVERIFIED |
| `clip` | wl-clipboard, xclip or xsel (UNVERIFIED); WSL: clip.exe and PowerShell (UNVERIFIED) | pbcopy and pbpaste, UNVERIFIED | clip.exe and PowerShell, UNVERIFIED |

Every macOS and Windows assumption is listed in [plugin/docs/platforms.md](plugin/docs/platforms.md),
together with the case of one Windows PC with WSL (two homes, two installs, one store remote).

## Tests

```bash
python3 tests/run_parallel.py                  # in parallel (--jobs N, default the CPU count)
python3 -m unittest discover -s tests          # serial, in one process
```

Read [CONTRIBUTING.md](CONTRIBUTING.md) first. The tests run `agent-mirror` only inside a sandbox guard:
`AGENT_MIRROR_HOME` moves every home-like location into a throwaway folder, and with
`AGENT_MIRROR_TEST_SANDBOX` set every command exits with code 97 if any location is outside it. The test
run refuses to start unless `agent-mirror debug paths` shows every location inside the sandbox. Fake `az`,
`rclone` and clipboard programs stand in for the real ones; a few test classes also run a real `rclone`,
when one is installed, against local folders only (its own config in the sandbox, no network). The suite passes on Linux (Python 3.9, 3.10)
and natively on Windows 11 (Python 3.11).

## License

MIT. See [LICENSE](LICENSE).
