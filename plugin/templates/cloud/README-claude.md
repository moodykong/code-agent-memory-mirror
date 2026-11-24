# Claude Code on the web: settings for @@PROJECT@@

Rendered by `agent-mirror cloud render --project @@PROJECT@@` from
`projects/@@PROJECT@@/env.json`. Re-render after changing that file to update this README, the host list
and the variable names; the setup script stays the same. Do not edit these files by hand.
Items marked UNVERIFIED have not been proven on a real cloud machine; `agent-mirror probe --full` checks them.
The same steps are in `runbook.json` (machine-readable) and `agent-mirror cloud runbook --project @@PROJECT@@`.

@@STEPS@@

## What the setup script does

`setup.sh` is a fixed bootstrap: paste it once per environment. The only project-specific text in it is
the project name, the store URL, the agent-mirror URL and the runtime marker, so changing the project
settings never means pasting it again.

- Clones the store to `~/agent-mirror-store` with the token. A read-only token is enough: it is used only
  here, before any session exists. Inside a session, pulls and the push of memory to an inbox branch go
  through the vendor's GitHub access for the repos you select, so select the store in every session; see
  "Inbox" below.
- Reads `tool.ref` from `store.json` on the store's default branch (now `@@TOOL_REF@@`), checks agent-mirror
  (`@@TOOL_REPO@@`) out at that ref to `~/code-agent-memory-mirror`, and links it onto PATH.
- Runs `agent-mirror cloud bootstrap --project @@PROJECT@@ --vendor claude`, which reads
  `projects/@@PROJECT@@/env.json` from the store's default branch (never an inbox branch) and, with the
  settings as they are now:
@@COMPANIONS_LINE@@
@@PYTHON_LINE@@
@@SETUP_LINE@@
  - runs `agent-mirror init-store --adopt` (writes the user config), `install --agents claude` (with
    agent-mirror 0.5.9 or later it also links agent-mirror's own `plugin/` folder as
    `~/.claude/skills/agent-mirror`, so its skills are `/agent-mirror:<skill>`) and `hooks install`
    (session start, memory write and session end hooks in `~/.claude/settings.json`, and, with
    agent-mirror 0.5.6 or later, the Stop hook that asks the session to send or leave behind the files
    `agent-mirror box unsent` lists before it ends; since 0.5.7 only the files for the box, while small
    untracked files are left to the vendor's own hook that asks to commit them);
  - with agent-mirror 0.5.11 or later, links Claude's memory folders for the folder the setup script runs in
    and for `<that folder>/<repo name>` of the project, so the memory is in place before Claude Code starts
    (an assumption about where the vendor clones the repo; the session start links the real folders);
  - records a stamp of those setup inputs, the memory links and the agent-mirror commit on the machine
    (`~/.config/agent-mirror/bootstrap-stamp.json`, never in the store).
- Writes timings to `~/agent_setup_probe.txt`, and always exits 0.

## When the settings change

- A change to `python`, `setup_commands` or `companion_repos` in env.json, or to `tool.ref` in store.json,
  takes effect at the next session start: `session-start` pulls the store, moves agent-mirror to the pinned
  ref, compares the stamp with the default branch and runs the setup steps again for a project whose inputs
  changed (drift repair), within `--repair-timeout` (900 s by default). The steps must be safe to run twice
  (guard installs with `command -v`). A failed step is reported and the session goes on. Commit and push
  the change to the store's default branch.
- Each new session starts from the vendor's cached machine, which was set up with the old settings, so the
  repair repeats at every session start until the vendor rebuilds the machine. The vendor keeps its cached
  machine as long as the setup script is unchanged: to make it rebuild the machine with the new settings,
  raise the number on the `# revision:` line of the pasted script and save.
- If `store.json` pins an agent-mirror older than 0.5.2 (no `cloud bootstrap`), the script only links the
  store and installs the hooks; `cloud render` warns about it.
- A changed store URL, a changed `tool.repo` or a different project needs a new paste. New hosts and new
  variable names (re-render to see them) still go on the settings page.
- `agent-mirror probe` shows the last session start's steps with their times and exit status.
- A machine built before agent-mirror 0.5.6 has no Stop hook. Its session start adds it (and says so), but
  the cached machine keeps the old settings, and a hook added during a session may only be used from a later
  session: pin 0.5.6 or later in `store.json` and raise the `# revision:` line once to rebuild the machine.
- A machine built before agent-mirror 0.5.9 has no plugin link. Its session start adds it (step
  `plugin link check`, which never fails the session); Claude Code may only load it from a later session.
- A machine built before agent-mirror 0.5.11 has no memory links from the setup. Its session start makes
  them (drift repair) and prints each project's memory index right away, with nothing to do; raise the
  `# revision:` line once so the vendor rebuilds the machine with the links in place before Claude Code starts.
- An environment set up before agent-mirror 0.5.13 lacks `CLAUDE_CODE_DISABLE_AUTO_MEMORY=0`: add that one variable
  on the settings page (no new paste of the setup script); until then each session start prints the index.
- Every session start ends with each project's newest box sessions and their notes, and the shared folders
  that have notes, within `session-start --box-timeout` (20 s by default); it prints one line when it cannot
  list. `box send` in a cloud session needs `--note "<what these files are and why>"`; pin agent-mirror
  0.5.3 or later in `store.json`, since the first-session prompt uses `--note` (`cloud render` warns).

## Notes

- `CLAUDE_CODE_REMOTE=true` already tells agent-mirror it runs in `claude-cloud`; do not set `AGENT_RUNTIME`.
- UNVERIFIED: whether Claude Code in the cloud honours a user-level `~/.claude/settings.json`
  written by the setup script, and whether `$HOME` in the setup script is the session's home.
  If the session-start lines do not appear at the start of a session, ask the agent to run
  `agent-mirror session-start` and read the memory index it prints.
- Memory: Claude Code keeps its auto memory off in hosted sessions. `CLAUDE_CODE_DISABLE_AUTO_MEMORY=0`, one of
  the values in `env-vars.txt` (not a secret), turns it on: Claude Code then loads the project's `MEMORY.md`
  through the memory link made during setup and keeps it up to date (verified on a real session). Where it does
  not load it (the variable is missing, the link was made only at session start, or a session above several
  clones), each session start prints the index itself, in a block that starts with `=== BEGIN agent-mirror memory
  index`, shortened to fit what Claude Code takes from a hook. `doctor` and `probe` show whether the variable is
  set. `{"cloud": {"print_memory_index": "always"}}` or `false` in `store.json` changes when the index is printed.
- Several repos in one session: when the session starts in a folder above several clones,
  `agent-mirror session-start` scans the child folders (depth 1 and 2) for git repos, matches each origin URL
  to a project's `repo` in the store, and sets up every match. Repos without a project entry are listed and
  left alone. Claude keys memory to the folder the session runs in: with exactly one matching project that
  folder's memory is linked too; with several, the agent is given each project's memory index path and index
  to read (UNVERIFIED how Claude picks the folder in that case).

@@INBOX_NOTE@@
@@BOX_NOTE@@
