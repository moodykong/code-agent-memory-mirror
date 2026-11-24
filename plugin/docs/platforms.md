# Platforms

> **WARNING: run the tests only with the sandbox guard.** An early test run on native Windows isolated
> HOME while the program read USERPROFILE and APPDATA there, so it changed the real user profile; the
> guard below (`AGENT_MIRROR_HOME` plus `AGENT_MIRROR_TEST_SANDBOX`, see CONTRIBUTING.md) now makes that
> impossible, and the test suite refuses to start without it.

agent-mirror is plain Python 3.8+ with the standard library only. It never runs a shell string:
every program it starts gets a list of arguments, and every path goes through `os.path` or `pathlib`.
Everything that differs between operating systems lives in one module,
`plugin/agent_mirror/platforms.py`, plus the scheduler content in `plugin/agent_mirror/timer.py`.
Both can be unit-tested on any OS by passing a platform name and an environment mapping.

## What is verified

| | Linux (including WSL 2) | macOS | Windows (native) |
| --- | --- | --- | --- |
| Test suite | runs and passes (Python 3.9 and 3.10) | UNVERIFIED | runs and passes natively (Python 3.11, Windows 11), under the sandbox guard, from a copy in the temp folder; one POSIX-shell test skipped; the real profile's before and after fingerprints were identical (0.3.0, and again for 0.4.0, 0.5.0 and 0.5.1) |
| Folder mapping (homes, config, cache) | verified | unit-tested only | verified under `AGENT_MIRROR_HOME`; the real-profile mapping (USERPROFILE, APPDATA) unit-tested only; Claude home verified |
| Claude memory folder name (slug) | verified | UNVERIFIED | verified (see below) |
| Links | symlinks, verified | symlinks, UNVERIFIED | symlinks verified (Developer Mode on); real junctions verified by test; managed copies verified with a simulated symlink failure only |
| Scheduler (`timer`) | systemd user timer, file content unit-tested, enabling UNVERIFIED in tests | launchd, content unit-tested only | schtasks dry-run command verified by test; enabling UNVERIFIED |
| Hook commands | verified format | UNVERIFIED | written and recognised by test; UNVERIFIED that Claude Code on Windows runs them |
| Launcher | `plugin/bin/agent-mirror` | same file | `plugin/bin/agent-mirror.cmd` (tests run the Python launcher directly) |
| Clipboard (`clip`) | fake tools only | fake tools only | fake tools only (real clipboards are never touched by tests) |

"Verified" means the test suite exercised it on Linux (WSL 2, Ubuntu) or natively on Windows 11 with
Python 3.11, inside the test sandbox, or (for the Claude home and folder names) that it was read from the
Claude home of a real Windows 11 machine. Nothing has run on a real Mac. Each assumption below that is
marked UNVERIFIED should be checked before anyone relies on it.

## AGENT_MIRROR_HOME and the test sandbox

One module, `plugin/agent_mirror/platforms.py`, turns the environment into every home-like location: the
user home, the Claude and Codex homes, the shared skills folder, the companion repos folder, the user
config folder, the cache, the backups folder, the systemd user folder, the LaunchAgents folder and the
temp folder used for staging.
Nothing else in the program reads HOME, USERPROFILE, APPDATA, LOCALAPPDATA or XDG_* or calls
`os.path.expanduser`. `agent-mirror debug paths` prints every resolved location as JSON.

- `AGENT_MIRROR_HOME=<dir>` replaces the user home on every platform. Every location is derived from it,
  and the config is `<dir>/.config/agent-mirror/config.json` on Linux, macOS and Windows alike. HOME,
  USERPROFILE, APPDATA, XDG_CONFIG_HOME, CLAUDE_CONFIG_DIR, CODEX_HOME and TEMP/TMP/TMPDIR are ignored
  unless they point inside `<dir>`. Useful for tests, and for keeping a second, separate setup.
- `AGENT_MIRROR_TEST_SANDBOX=<dir>` is a tripwire. Before any command does anything, every location is
  resolved and compared with `<dir>` (real paths, case-insensitively on Windows); if one is outside, the
  command exits with code 97 and changes nothing. In that mode the program also never starts a real
  scheduler (systemctl, launchctl, schtasks) or clipboard tool (clip, PowerShell, pbcopy, pbpaste,
  wl-copy, wl-paste, xclip, xsel) unless the program found on PATH is itself inside `<dir>`.

## Secret files on Windows

Windows ignores the 0600 permission bits. Where agent-mirror writes or reads a secret file
(`cloud secrets --out`, `box rclone-env --out`, the `local-file` recipe), "private" means owner-only
(0600) on Linux and macOS, and **inside the user profile** on Windows, whose own permissions keep other
accounts out. The messages say which: a file written outside the profile on Windows is reported as
readable by other accounts, a `local-file` source outside the profile becomes "needs you: move it inside
your user profile", and `--replace` refuses a file outside the profile.

## Verified on Windows (Windows 11, read from a real Claude home)

- Claude Code's home is `%USERPROFILE%\.claude`.
- The memory folder for project `C:\Users\Name\my-project` is
  `%USERPROFILE%\.claude\projects\C--Users-Name-my-project\memory`: every character that is not a
  letter or digit becomes `-`, including the colon, the backslashes and spaces. A path containing
  ` - ` (space, dash, space) becomes `---`.
- The drive letter keeps the case it has in the path (upper case in the paths Windows reports).

agent-mirror's slug code (`claude_slug` in `platforms.py`) applies exactly this rule, and the tests cover
these cases.

Verified by the test suite running natively on Windows 11 (Python 3.11), inside the sandbox:

- install, uninstall and the backups with real symlinks (this machine allows them), real directory
  junctions (`mklink /J`: made, detected, read and removed), and the junction or managed-copy fallback
  when a symlink fails (simulated failure);
- init-store create and adopt, and the refusal of a store inside a project repo, with case-insensitive
  path comparisons;
- hooks install and uninstall in Claude's settings (quoted, forward-slash launcher path to
  `agent-mirror.cmd`), the memory-write hook, sync and the inbox flow with Git for Windows;
- programs found as `.cmd` files through PATH (`az.cmd`, `rclone.cmd` fakes), run with argument lists;
- archive mode with the Windows `tar` (bsdtar) and Python's safe extraction; forward slashes in tables of
  contents; rendered shell scripts written with LF line endings;
- box folder owners (`_owners.json`) and nested archive names, with the fake `az` and `rclone` and with a
  real Windows rclone against local folders (0.4.0);
- session namespaces (send, manifest, `box sessions`, `box fetch --session`, promote, prune, receive) with
  the fake `az` and `rclone` and a real Windows rclone against local folders (0.5.0);
- multi-repo discovery, cloud render, runbooks, cloud secrets and the timer dry run (schtasks).

Everything else about Windows below is still UNVERIFIED, in particular how Claude Code on Windows runs hook
commands, enabling a scheduled task, and the real clipboard tools.

## Folders

| What | Linux and macOS | Windows |
| --- | --- | --- |
| home (`~`) | `$HOME` | `%USERPROFILE%` (or `%HOMEDRIVE%%HOMEPATH%`) |
| Claude Code home | `~/.claude`, or `$CLAUDE_CONFIG_DIR` | `%USERPROFILE%\.claude`, or `%CLAUDE_CONFIG_DIR%` |
| Codex home | `~/.codex`, or `$CODEX_HOME` | `%USERPROFILE%\.codex`, or `%CODEX_HOME%` |
| shared skills | `~/.agents/skills` | `%USERPROFILE%\.agents\skills` |
| Claude skills | `<claude home>/skills` | `<claude home>\skills` |
| companion repos (cloud) | `~/companions` | `%USERPROFILE%\companions` |
| agent-mirror config | `${XDG_CONFIG_HOME:-~/.config}/agent-mirror/config.json` | `%APPDATA%\agent-mirror\config.json` |
| hook log | Linux `${XDG_CACHE_HOME:-~/.cache}/agent-mirror/sync.log`, macOS `~/Library/Caches/agent-mirror/sync.log` | `%LOCALAPPDATA%\agent-mirror\sync.log` (Microsoft Store Python: see below) |
| backups | `~/.agent-mirror-backups/<timestamp>/` | `%USERPROFILE%\.agent-mirror-backups\<timestamp>\` |
| with `AGENT_MIRROR_HOME` set | everything under it; config `<dir>/.config/agent-mirror` | the same, on Windows too |

The Microsoft Store Python is a packaged app: Windows keeps the new files and folders it writes under
`%LOCALAPPDATA%` and `%APPDATA%` in `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.<version>_<id>\LocalCache\Local`
(and `...\LocalCache\Roaming`), and shows them at the usual place to that Python only. Other programs (Task
Scheduler, an editor, the agent app) find `%LOCALAPPDATA%\agent-mirror\sync.log` only at the package path.
Since 0.5.3 agent-mirror recognises that Python (its executable or `sys.base_prefix` is in a
`PythonSoftwareFoundation.Python...` package folder) and, where it prints the config, cache or log path
(`doctor`, `probe`, `timer install`, `sync --log`), also prints the real location: the package path when a
file is there, nothing when the file was at the usual place before (Windows changes existing files in
place), and "will be on disk at" when nothing was written yet. Behaviour with any other Python is
unchanged. The path computation is tested with made-up paths on every OS; UNVERIFIED on a real machine with
that Python since this change. To avoid the redirection, use the python.org installer or `uv python install`.

UNVERIFIED (macOS): Claude Code and Codex use `~/.claude` and `~/.codex` there too.
UNVERIFIED (Windows): Codex uses `%USERPROFILE%\.codex` and reads `AGENTS.md` and `~/.agents/skills`
from the same places as on Linux. (Claude's `%USERPROFILE%\.claude` is verified, see above.)

Skills folders: agent-mirror links store skills one by one into the shared folder (`~/.agents/skills`)
and into each selected agent's own folder. Only Claude has its own folder in this model; Codex reads the
shared one. UNVERIFIED: older Codex versions that read `~/.codex/skills` instead; agent-mirror neither
reads nor writes that folder.

## git and folders owned by Administrators

A store or agent-mirror clone made from an elevated (administrator) shell belongs to the Administrators
group. git 2.35.2 and later then refuse it when started without elevation (Task Scheduler, the agent app):
`fatal: detected dubious ownership in repository at '...'`. Since 0.5.3 `sync`, `session-start`, the cloud
self-update, `cloud bootstrap`, `init-store` and `probe` say so in one line with the command that allows it,
and `doctor` reports it as a PROBLEM for the store and the agent-mirror clone:

```
error: git refuses C:\Users\you\agent-store: "detected dubious ownership" (the folder belongs to another user or group, such as Administrators when it was cloned from an elevated shell). Allow it once with: git config --global --add safe.directory C:/Users/you/agent-store
```

agent-mirror never changes your git config itself. The path in the command is the one git names, with
forward slashes. Tested with git's own `GIT_TEST_ASSUME_DIFFERENT_OWNER` switch on Linux; the message
format is from a real Windows 11 machine.

## Links

`install` and `apply` always try a symlink first.

- Linux and macOS: symlinks always work for a normal user.
- Windows: a symlink needs Developer Mode or admin rights. When the symlink fails, agent-mirror uses:
  - a directory junction (`cmd /c mklink /J`) for folders (each skill, the memory folder). Junctions
    need no special rights, but only work within local NTFS drives.
  - a managed copy for single files (`CLAUDE.md`, `AGENTS.md`). The copy is recorded in the backup
    manifest. `doctor` shows it as `COPY (copy, re-run install after editing)`. Edit the store copy,
    then run `install` again: it refreshes the copy and keeps the old one in the backup folder.
    `uninstall` removes a managed copy only when it still matches the store copy. `plan` shows a managed
    copy as `linked`, and as out of date once the store's file changed; `install` and `apply` then
    refresh it.
- `install` prints which method it used for each link, and the manifest records it.
- The plugin link (`<claude home>/skills/agent-mirror` to the program's own `plugin/` folder, since 0.5.9) is
  a folder link: a symlink, else on Windows a junction, never a managed copy (a copy would go stale). When
  neither can be made, `install` reports the error and makes nothing. Junction creation for it is tested with
  a simulated symlink failure; Claude Code loading the plugin through a junction is UNVERIFIED (through a
  symlink it was seen on Linux, Claude Code 2.1.328). Codex gets no plugin link: its manifest
  (`plugin/.codex-plugin/plugin.json`) only carries the same name.

Verified by test on Windows 11 (Python 3.11): junction creation through `cmd /c mklink /J`, junction
detection (reparse tags on Python 3.11), reading the target (without the `\\?\` prefix Windows adds) and
removal with `os.rmdir`. UNVERIFIED: junction detection through `os.path.isjunction` on Python 3.12+,
and Claude Code following a junction for its memory folder.

## The Claude memory folder

Claude Code keeps per-project memory in `<claude home>/projects/<slug>/memory`, where `<slug>` is the
project path with every character that is not a letter or digit turned into `-`. agent-mirror does not
assume the name: it first looks for an existing folder under `<claude home>/projects/` that matches the
computed slug of the project's real path or its absolute path, and on Windows also the form with the
drive letter in the other case (`C--Users-...` and `c--Users-...`). Only when none exists does it
create the computed one, and it says so. `install --memory-dir PATH` overrides the whole search.

Verified (Windows): the slug rule and the drive letter's case, see "Verified on Windows". agent-mirror
still also tries the other drive-letter case when it looks for an existing folder, which is harmless.
UNVERIFIED (macOS): that Claude Code uses the resolved path (for example
`/private/var/...` rather than `/var/...`); agent-mirror tries both.

## Hooks

`hooks install` writes three hooks into `<claude home>/settings.json` (four on a cloud runtime: also the
Stop hook, `hook stop-check`, which Linux cloud machines run), each with an absolute path to
the launcher for the current OS:

- Linux and macOS: `'/path/to/plugin/bin/agent-mirror' session-start` (shell quoting).
- Windows: `"C:/path/to/plugin/bin/agent-mirror.cmd" session-start` (double quotes, forward slashes).

UNVERIFIED (Windows): which shell Claude Code uses for hook commands on native Windows (it is
documented to need Git for Windows, so probably Git Bash), and that the quoted forward-slash path to a
`.cmd` file runs from it. UNVERIFIED (all platforms): the `async` key on the PostToolUse hook.
UNVERIFIED (Claude Code on the web): that it runs a user-level Stop hook, and that a hook added to the
settings during a running session is used in that session (see project-config.md, "Unsent files").

## Scheduler (`timer`)

- Linux: `~/.config/systemd/user/agent-mirror-sync.service` and `.timer`, enabled with
  `systemctl --user daemon-reload` and `systemctl --user enable --now agent-mirror-sync.timer`.
  On WSL, systemd must be on (`[boot] systemd=true` in `/etc/wsl.conf`); without it, the enable step
  fails and agent-mirror says so. The unit runs the current Python with the launcher script.
- macOS (UNVERIFIED): `~/Library/LaunchAgents/agent-mirror.sync.plist` with `StartInterval`,
  loaded with `launchctl bootstrap gui/<uid> <plist>` (after a `launchctl bootout` that may fail).
  The plist carries the `PATH` from install time so `git` is found. Output goes to
  `~/Library/Logs/agent-mirror-sync.log`.
- Windows (UNVERIFIED): `schtasks /Create /TN agent-mirror-sync /SC MINUTE /MO <minutes> /TR "<command>" /F`.
  The command uses `pythonw.exe` (next to the current `python.exe`) so no console window opens, and
  `sync --log` writes output to the hook log. schtasks limits `/TR` to 261 characters; agent-mirror
  warns when the command is longer.

`timer install --dry-run` prints the files and commands for the current OS without writing or running
anything.

## Running programs

- On Windows, programs are found through `PATH` with their `.exe`, `.cmd` or `.bat` suffix
  (`az` is `az.cmd`), using `shutil.which`, and started with an argument list (verified by test with
  `.cmd` fakes for az and rclone).
- Transfers (`az`, `rclone`) run in their own process group so a timeout also stops their children
  (azcopy under az): `killpg` on Linux and macOS, `taskkill /T` on Windows (UNVERIFIED).
- The sync lock checks whether the process holding it is alive. On Windows this uses
  `OpenProcess` through `ctypes` (never `os.kill`, which would end the process on Windows); if that
  fails, a lock older than 15 minutes is treated as stale.
- Commands shown by `--dry-run` use POSIX quoting on every OS, with secret values replaced by `***`.

## Mounting the box (`box mount`, rclone only)

- Linux: needs `/dev/fuse` and a `fusermount3` or `fusermount` program (package `fuse3`); agent-mirror
  checks both first and says which is missing. The mount runs with `--daemon`; `box unmount` uses
  `fusermount3 -u`. Verified only that the command is built correctly; UNVERIFIED on cloud machines,
  where containers often have no FUSE. `probe --full` reports whether mounting looks possible.
- macOS (UNVERIFIED): needs macFUSE (`/Library/Filesystems/macfuse.fs`); unmount with `umount`.
- Windows (UNVERIFIED): needs WinFsp; `rclone mount` cannot run as a daemon there, so agent-mirror
  prints the command to run in its own window.

## Clipboard (`clip`)

`agent-mirror clip copy FILE`, `clip check` and `clip clear` pick the first backend that is present:

| Where | Copy | Read back | Clear |
| --- | --- | --- | --- |
| Windows, and WSL when `clip.exe` and `powershell.exe` are on PATH | PowerShell `Set-Clipboard`, text read as UTF-8 from stdin | PowerShell `Get-Clipboard -Raw` (UTF-8 output) | PowerShell `Set-Clipboard -Value $null` |
| macOS | `pbcopy` | `pbpaste` | copy an empty text |
| Linux with `WAYLAND_DISPLAY` | `wl-copy` | `wl-paste --no-newline` | `wl-copy --clear` |
| Linux with `DISPLAY` | `xclip -selection clipboard` (then `xsel --clipboard`) | the same tool | empty text, or `xsel --clipboard --clear` |

WSL is detected by `microsoft` in `/proc/version`; without the Windows tools on PATH it falls back to the
Linux tools. With no backend, `clip` says what to install and exits with code 3.

Verified on a real clipboard: WSL on Windows 11 only (copy, read back and clear, with a host list, a shell
script and a values file; the clipboard text matched the source byte for byte). Copying goes through
PowerShell, not `clip.exe`, because `clip.exe` needs UTF-16 with a byte order mark and leaves that mark on
the clipboard as an invisible first character. Native Windows, macOS and Linux desktops are UNVERIFIED.

## Two homes on one Windows PC (Windows plus WSL)

A Windows PC with WSL has two separate home folders: the Windows one (`C:\Users\<you>`) used by
native Windows agents, and the Linux one (`/home/<you>`) inside WSL used by agents started there.
They do not share `~/.claude`, `~/.codex` or the agent-mirror config.

Treat them as two machines:

1. Clone the store separately in each home (for example `C:\Users\<you>\agent-store` and
   `~/agent-store` in WSL), both from the same store remote.
2. Run `agent-mirror init-store <that path> --adopt` and `agent-mirror install` in each.
3. `sync` in each one commits and pushes to the same remote; `MEMORY.md` merges by union lines.

Do not point a WSL install at the Windows clone through `/mnt/c/...` (or the reverse): file modes,
line endings and symlinks behave differently across that boundary, and two agents writing one clone
at once can collide.

The Claude memory folder slug also differs between the two homes, because the project path differs
(`C:\Users\<you>\code\app` becomes `C--Users-<you>-code-app`, while `/home/<you>/code/app` becomes
`-home-<you>-code-app` and `/mnt/c/Users/<you>/code/app` becomes `-mnt-c-Users-<you>-code-app`).
Each home's install links its own slug folder to the same `memory/<project>/` in its own store clone.

## Cloud self-update and companion repos

On a cloud runtime `session-start` brings agent-mirror's own clone to the ref pinned in the store's
`store.json` (read from the default branch since 0.5.2; only when the clone's origin is `tool.repo`), with `git fetch --depth 1` for the shallow
clone the setup scripts make (a full clone is fetched without `--depth`, so it stays full), and runs the
new code once (the `AGENT_MIRROR_SELF_UPDATED` variable stops a loop). With `AGENT_MIRROR_TEST_SANDBOX`
set it never fetches into or checks out a clone outside the sandbox. It also links each project's
companion repos from `~/companions/<dir>` to `../<dir>` beside the clone, in Python. Both are exercised by
the test suite on Linux and natively on Windows (a local bare repo as the tool's origin); on a real cloud
machine they are UNVERIFIED.

Since 0.5.2 the setup scripts are fixed bootstraps that run `agent-mirror cloud bootstrap`, and a cloud
`session-start` repairs setup drift after the self-update (see project-config.md, "Cloud setup and drift
repair"). The test suite runs the rendered Claude setup script, and the one 0.5.1 rendered, with bash on
Linux against local bare repos (skipped where bash or `timeout` is missing, so on native Windows); on a
real cloud machine the bootstrap and the drift repair are UNVERIFIED. The drift repair stops a command
that runs out of time together with everything it started (a process group on Linux and macOS,
`taskkill /T` on Windows).

Since 0.5.9 `cloud bootstrap` (through `install`) also makes the plugin link for Claude, and a cloud
`session-start` makes it on a machine built before (step `plugin link check`, after `hooks check`; local file
operations only, logged, never failing the session). On a real cloud machine both are UNVERIFIED.

## The memory index on cloud machines

Verified in two real Claude Code on the web sessions (2026-11-24):

- In a hosted session the harness's auto memory is OFF: the model's system prompt had no memory section, although
  the memory link of the session's project folder had existed for an hour before Claude Code started, and none of
  `CLAUDE_CODE_DISABLE_AUTO_MEMORY`, `CLAUDE_CODE_SIMPLE`, `CLAUDE_CODE_SAFE_MODE` or
  `CLAUDE_CODE_DISABLE_CLAUDE_MDS` was set (`CLAUDE_CODE_REMOTE=true` was). This is why the earlier sessions had no
  index in context.
- With `CLAUDE_CODE_DISABLE_AUTO_MEMORY=0` among the environment's variables (documented: "Set to 0 to force auto
  memory on even when --bare mode or autoMemoryEnabled: false would otherwise disable it"), a new session had the
  memory section, naming `/root/.claude/projects/-home-user/memory/`, and the whole `MEMORY.md` in context from the
  harness, read through agent-mirror's link, with complete summaries. The user instructions were current too.
- So the harness follows the link, and the link must exist before Claude Code starts: the links `cloud bootstrap`
  makes during setup (since 0.5.11) are what make it work. A multi-repo session starts above the clones, outside any
  git repo, so its project folder is the session folder (`/home/user`).
- `autoMemoryEnabled: true` in settings is the same as leaving it unset: it cannot turn memory on there.

Since 0.5.13, `cloud render` lists `CLAUDE_CODE_DISABLE_AUTO_MEMORY=0` among a Claude environment's values, and a
cloud `session-start` prints the index itself only where Claude Code does not load it (see project-config.md, "The
memory index at a cloud session start"); with the variable set and the link in place before the session, it prints
one line instead. `doctor` and `probe` on a cloud runtime say whether auto memory is forced on.

Documented limits: a hook's plain stdout is capped at 10,000 characters, measured over the whole output; over the
cap Claude Code saves it to a file and gives Claude only the path and a preview of the first 2,000 characters
(code.claude.com/docs/en/hooks, "JSON output"); a cloud `session-start` keeps everything it prints within 9,000.
The loader reads the first 200 lines or 25KB of `MEMORY.md`, whichever comes first, and drops the rest
(code.claude.com/docs/en/memory); a developer machine warned "MEMORY.md is 25.9KB (limit: 24.4KB)", so agent-mirror
reads 25KB as 25,000 bytes. `doctor`, `sync` (developer machines) and a cloud session start warn about an index
over either limit.

ASSUMED (the vendor's layout): the setup script runs in the folder where a session with several repos starts
(`/home/user`), and each selected repo is cloned into `<that folder>/<repo name>`, where a session with one repo
starts. `session-start` links the folders the session really runs in, so a wrong assumption leaves only an unused
link (and that session's index is printed).

VERIFIED on a real session (2026-11): with auto memory forced on, a memory saved by the session through Claude
Code's own memory folder lands in the store clone through the link; the memory-write hook runs `sync`, which
pushes an inbox branch through the vendor's GitHub access (the store repo must be selected in the session); the
next developer sync applies it, with the index union-merged, and deletes the branch.

Still UNVERIFIED on a real machine:

- whether the harness reads `MEMORY.md` again after the session-start hook pulled the store, or keeps the copy it
  read when Claude Code started (from the cached machine's store clone, which may be older);

## Claude Code on the web: what a real session showed

Checked in real sessions with an rclone box (2026-11):

- The setup script runs as root with the project already cloned, has direct access to GitHub, and finished in seconds. It can clone a private store with a token and public repos without one.
- A user settings file written by the setup script is honoured: the session-start hook ran and linked the memory folder.
- Inside a running session all GitHub traffic goes through the vendor's proxy, which serves only the repos selected for that session. The token used at setup no longer applies. Select the store repo next to the project in every session, or the store cannot be pulled and memory cannot be pushed to the inbox branch.
- A public repo that the user does not own cannot be selected. Clone it in the setup script and link it at session start.
- The rclone box worked through the proxy: listing, fetching an archived folder, sending a file.
- `box mount` is not possible there (no FUSE helper). Fetch on demand is the method.
- With two repos selected the session starts in the folder above the clones; project discovery and the extra memory link for that folder worked.

Checked with 0.5.0 in three hosted cloud sessions of one vendor, with a consumer cloud drive as the box
through rclone (2026-11):

- Two sessions each sent a result with a label; a third session listed both with `box sessions` and fetched
  both by label with `box fetch --session`.
- The setup script finished in seconds, and a public companion repo cloned by it was linked next to the
  project at session start.
- On that remote every rclone start plus its round trip costs several seconds, and 0.5.0 made one call per
  session in several commands: with 8 sessions, a fetch by label took minutes and pruning 5 small sessions
  took over two minutes. Since 0.5.1 the sessions commands make a fixed number of calls (see "Cost on slow
  remotes" in project-config.md); that is checked with the fake tools, not yet on that remote again.

