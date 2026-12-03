"""session-start: run at the start of every agent session.

Every runtime: pull the store. On a cloud runtime also: bring agent-mirror's own
clone to the ref pinned in store.json (then run again once with the new code),
repair setup drift (run the setup steps again for a project whose python,
setup_commands or companion_repos changed since `cloud bootstrap`; bootstrap.py),
dependency sync in the project folder, the project's session_start_commands,
install for the runtime's agent (every unit that needs no decision, including the
memory link), and links to the project's companion repos. Always prints the
memory index path. On a cloud runtime, once the projects are known and before the
dependency sync, start commands and linking, it prints each project's memory index
itself, in a delimited block (memory_index.py; off with --no-memory-index or
store.json cloud.print_memory_index false), and it ends with each project's newest box
sessions and their notes, and the shared folders that have notes (box/notes.py;
bounded by --box-timeout); on a cloud runtime for Claude it also adds hooks the
machine lacks (the Stop hook on a machine set up before it existed) and makes the
plugin link in Claude's skills folder when it is missing (pluginlink.py). On every
runtime it records the session baseline in each project clone that has a box
(box/unsent.py; what `box unsent` and the stop check count from). On a developer
machine it ends with one line per project whose box folders owned by this machine
changed since its last push (box/owners.py; offline, bounded by
--push-check-timeout). Each step's name, times and exit status (never its
output) go to <cache>/session-start.jsonl (steplog.py); `agent-mirror probe`
shows the last record.

Output budget (cloud runtimes): Claude Code adds what the SessionStart hook prints
to the model's context only up to a cap (memory_index.HOOK_OUTPUT_CAP, 10,000
characters, measured over the whole output; over it the model gets a file path and
the first 2,000 characters), so everything a cloud session-start prints is kept
within memory_index.HOOK_OUTPUT_BUDGET characters, and the memory index comes as
early as it can, so that even a preview would start with it. It counts what it
prints (also across the re-run with the updated tool), and shortens by priority,
not by position: only routine lines, one per link or folder made (ROUTINE), are
summarised; a warning, a refusal, "left alone", "something is already at", a step
result or a header line is kept, unless the whole output would otherwise pass a
hard ceiling. One line says what was left out (held_line). In order:

- the lines before the index (pull, update, drift repair, hooks, plugin link,
  discovery), printed as they come (CountingStdout): routine lines past
  PREAMBLE_BUDGET are summarised; every line is kept up to a ceiling that leaves
  INDEX_MIN, the summary line and TAIL_MIN;
- the box listing and the setup work (dependency sync, start commands, linking:
  two routine lines per new store skill) run with their output kept back, so that
  everything still to print is known;
- the memory index path lines, then the blocks, sized last (_print_index_and_setup).
  By priority: the setup lines that are not routine; every index line with its
  complete title and file name; the box listing (what it needs, up to
  BOX_NOTES_RESERVE, never less than its pointer line); the index summaries. The
  routine setup lines are printed only when the blocks lose nothing by it, else
  summarised. The timing line gets the room its steps need (timing_room);
- the setup work's lines, in their order;
- the box listing, in what is left, down to a one-line pointer;
- the timing line, cut to the room kept for it (at most TIMING_BUDGET).

A developer machine prints nothing of this, keeps its order and holds nothing back.
"""

import contextlib
import io
import os
import shlex
import shutil
import sys
import time

from agent_mirror import __version__
from agent_mirror.apply import apply_plan
from agent_mirror.companions import link_companions
from agent_mirror.plan import Plan
from agent_mirror.platforms import current
from agent_mirror.projects import discover_projects
from agent_mirror.runtime import CLOUD_RUNTIMES, agent_for_runtime, detect_runtime
from agent_mirror.selfupdate import self_update
from agent_mirror.steplog import StepLog
from agent_mirror.util import git, git_refusal, is_git_toplevel, out, run, short, tilde, upstream, warn

PRINTED_VAR = "AGENT_MIRROR_SESSION_PRINTED"  # characters the first run printed, for the re-run with the updated tool
PREAMBLE_BUDGET = 4000  # characters before the memory index past which routine lines are summarised
HELD_LINE = 250  # at most this many characters for the line that summarises what was left out
TIMING_BUDGET = 600  # characters of the timing line (the step log has the rest)
BOX_NOTES_RESERVE = 1000  # characters kept for the box notes (at most what they need) when the blocks are sized
NOTES_MIN = 300  # characters always left for the box notes (room for one pointer line)
INDEX_MIN = 1000  # characters always left for the memory index path lines and blocks
TAIL_MIN = TIMING_BUDGET + HELD_LINE + NOTES_MIN  # what must still fit after the setup work
# Routine lines: one per link or folder made, as many as the store has skills. Only these are summarised when the
# output grows long; every other line (a warning, a refusal, "left alone", "something is already at", a step
# result, a header line) is kept, unless the output would otherwise pass its hard ceiling.
ROUTINE = ("linked ", "would link ", "created the folder ", "would create the folder ")
NOTICE = ("warning: ", "error: ")


class CountingStdout:
    """sys.stdout during a cloud session-start: passes everything through and counts the characters.

    limit(routine_after, ceiling) shortens what follows by priority, not by position: a routine line (ROUTINE) that
    would take the count past routine_after is held back, and any line that would take it past the ceiling is held
    back (counting the warnings among them). release() ends that and prints one line saying what was held back."""

    def __init__(self, stream, start=0):
        self._stream = stream
        self.count = start
        self.routine_after = None
        self.ceiling = None
        self.routine = {}  # routine prefix: lines held back
        self.other = 0  # other lines held back at the ceiling
        self.warnings = 0  # of those, warnings and errors
        self._line_start = True
        self._in_held = False  # the rest of a held line follows (print writes the newline separately)

    def write(self, text):
        if not text:
            return 0
        if self._in_held:
            self._in_held = not text.endswith("\n")
            return len(text)
        if self._line_start and self._hold(text):
            self._in_held = not text.endswith("\n")
            return len(text)
        self.count += len(text)
        self._line_start = text.endswith("\n")
        return self._stream.write(text)

    def _hold(self, text):
        size = len(text) + (0 if text.endswith("\n") else 1)
        first = text.split("\n", 1)[0]
        kind = routine_kind(first)
        if self.ceiling is not None and self.count + size > self.ceiling:
            if kind:
                self.routine[kind] = self.routine.get(kind, 0) + 1
            else:
                self.other += 1
                self.warnings += 1 if first.startswith(NOTICE) else 0
            return True
        if kind and self.routine_after is not None and self.count + size > self.routine_after:
            self.routine[kind] = self.routine.get(kind, 0) + 1
            return True
        return False

    def __getattr__(self, name):
        return getattr(self._stream, name)

    @classmethod
    def install(cls, env=None):
        env = os.environ if env is None else env
        try:
            start = max(0, int(env.get(PRINTED_VAR) or 0))
        except ValueError:
            start = 0
        counter = cls(sys.stdout, start)
        sys.stdout = counter
        return counter

    def limit(self, routine_after, ceiling):
        """Hold back routine lines past routine_after characters in all, and every line past the ceiling."""
        self.routine_after, self.ceiling = routine_after, ceiling

    def release(self):
        """Stop holding lines back; when some were, say so in one line."""
        self.routine_after = self.ceiling = None
        self._in_held = False
        if not self._line_start:
            self.write("\n")
        line = held_line(self.routine, self.other, self.warnings)
        self.routine, self.other, self.warnings = {}, 0, 0
        if line:
            self.write(line + "\n")
            self.flush()

    def remove(self):
        if sys.stdout is self:
            sys.stdout = self._stream

    def handoff(self):
        return {PRINTED_VAR: str(self.count)}


def timing_line(log, path, limit=TIMING_BUDGET):
    """The cloud timing line, cut to `limit` characters at a word; the step log file is always named."""
    where = " (%s)" % tilde(path) if path else ""
    head = "timing: "
    from agent_mirror.memory_index import shorten

    return head + shorten(log.summary(), max(40, limit - len(head) - len(where))) + where


def command_argv(spec, store_root, project_path):
    """argv for one configured command.

    A string is split into words like a shell would (no pipes, &&, redirects
    or variables); a list is used as it is. {store} and {project_dir} are
    replaced after splitting, so Windows paths survive. A leading ~ is expanded.
    """
    if isinstance(spec, (list, tuple)):
        argv = [str(a) for a in spec]
    else:
        argv = shlex.split(str(spec))
    done = []
    for a in argv:
        a = a.replace("{store}", store_root or "").replace("{project_dir}", project_path or "")
        if a == "~" or a.startswith(("~/", "~\\")):
            a = current().expand_user(a)
        done.append(a)
    return done


def run_project_command(spec, store_root, path, timeout, dry_run, what):
    """Run one configured command in the project folder. Returns its status for the step log."""
    argv = command_argv(spec, store_root, path)
    if not argv:
        return "skipped (empty command)"
    shown = " ".join(shlex.quote(a) for a in argv)
    if dry_run:
        out("would run in %s: %s" % (path, shown))
        return "skipped (dry run)"
    if not os.path.isdir(path):
        warn("project folder %s does not exist; skipped %s" % (path, what))
        return "skipped (no project folder)"
    if shutil.which(argv[0]) is None and not os.path.isfile(argv[0]):
        warn("%s not found; skipped %s (%s)" % (argv[0], what, shown))
        return "skipped (%s not found)" % os.path.basename(argv[0])
    start = time.time()
    rc, stdout, stderr = run(argv, cwd=path, timeout=timeout)
    took = int(time.time() - start)
    if rc == 0:
        out("%s ok in %d s: %s" % (what, took, shown))
        return "ok"
    tail = "\n".join((stderr or stdout).strip().splitlines()[-15:])
    warn("%s failed after %d s (%s): %s\n%s" % (what, took, shown, rc, tail))
    return "failed (%s)" % ("exit %s" % rc if rc is not None else short(stderr or "did not finish", 60))


def pull_store(store, timeout, dry_run):
    """Pull the store. Returns its status for the step log."""
    if not is_git_toplevel(store.root, timeout):
        refusal = git_refusal(store.root, timeout)
        if refusal:
            warn("%s; skipped the pull" % refusal)
            return "skipped (git refuses the store: dubious ownership)"
        warn("store %s is not a git clone; skipped the pull" % store.root)
        return "skipped (not a git clone)"
    up = upstream(store.root, timeout)
    if not up:
        warn("the store has no upstream branch; skipped the pull")
        return "skipped (no upstream)"
    cloud = detect_runtime() in CLOUD_RUNTIMES
    how = ["pull", "--rebase", "--autostash", "--quiet"] if cloud else ["pull", "--ff-only", "--quiet"]
    if dry_run:
        out("would run: git %s (store)" % " ".join(how[:-1]))
        return "skipped (dry run)"
    rc, _, stderr = git(store.root, how, timeout)
    if rc != 0:
        if cloud:
            rc_a, gitdir, _ = git(store.root, ["rev-parse", "--absolute-git-dir"], timeout)
            gitdir = gitdir.strip()
            if rc_a == 0 and any(os.path.isdir(os.path.join(gitdir, d)) for d in ("rebase-merge", "rebase-apply")):
                git(store.root, ["rebase", "--abort"], timeout)
                # a conflict with main's copies of this clone's own memory files: carry the changes over instead
                from agent_mirror.inbox import carry_onto_upstream

                done, said = carry_onto_upstream(store.root, gitdir, detect_runtime(), timeout)
                if done:
                    out("store: the rebase conflicted; %s" % said)
                    return "ok (carried onto %s)" % up
                warn("store pull --rebase conflicted and the changes could not be carried over (%s)" % said)
        warn("store pull failed (%s); using the local copy" % short(stderr or "no output"))
        return "failed (using the local copy)"
    out("store: pulled from %s" % up)
    return "ok"


def print_memory_index(store, project):
    idx = store.path("memory", store.memory_project(project), "MEMORY.md")
    if os.path.isfile(idx):
        out("memory index: %s" % idx)
    else:
        out("memory index: none yet for %s (it would be %s)" % (project, idx))
    pointers = str(store.load_env(project).get("pointers_file") or "").strip()
    if pointers:
        path = store.path(*pointers.replace("\\", "/").split("/"))
        if os.path.isfile(path):
            out("data pointers: %s" % path)
        else:
            warn("pointers_file %s in projects/%s/env.json does not exist" % (pointers, project))


def _setup_work(ctx, store, d, runtime, args, log):
    """Cloud session start: dependency sync, start commands, linking and companion links. Returns the exit code."""
    rc = 0
    agent = args.agent or agent_for_runtime(runtime)
    for project, path in d.matched:
        env = store.load_env(project)
        dep = env.get("dependency_sync")
        if dep:
            with log.step("dependency sync (%s)" % project) as st:
                st.status = run_project_command(
                    dep, store.root, path, args.sync_timeout, args.dry_run, "dependency sync"
                )
        commands = env.get("session_start_commands") or []
        for i, spec in enumerate(commands, 1):
            with log.step("session start command %d of %d (%s)" % (i, len(commands), project)) as st:
                st.status = run_project_command(
                    spec, store.root, path, args.sync_timeout, args.dry_run, "session start command"
                )
    projects = list(d.matched)
    parent = d.parent_link()
    if parent and agent == "claude":
        out(
            "the session runs above the clone of %s; also linking the memory folder of %s "
            "(Claude keys memory to the folder the session runs in)" % parent
        )
        projects.append(parent)
    with log.step("linking") as st:
        plan = Plan(ctx, [agent], projects)
        # the plugin link has its own step above ("plugin link check"), which never fails the session
        rc, _ = apply_plan(ctx, plan, args.dry_run, "install", plugin_link=False)
        for project, path in d.matched:
            link_companions(ctx.plat, project, path, store.load_env(project), args.dry_run)
        if rc != 0:
            st.status = "failed (exit %s)" % rc
    return rc


def _print_index_and_setup(store, names, runtime, args, log, counter, setup, gathered, skipped=None):
    """The memory index blocks of the projects in `names` (`skipped` maps the others to their step status), then
    the setup work's lines, all sized before anything is printed. Returns the characters left for the box listing.

    By priority: the setup lines that are not routine (warnings, refusals, "left alone", step results) come first,
    up to a ceiling that keeps room for one summary line, a box pointer line and the timing line; then every index
    line with its complete title and file name; then the box listing (what it needs, up to BOX_NOTES_RESERVE, and
    never less than one pointer line); then the index summaries; and the routine lines (ROUTINE: one per link or
    folder made) are printed only when the blocks lose nothing by it, and are otherwise summarised in one line. The
    room for the timing line is estimated from the steps so far (timing_room), not reserved at TIMING_BUDGET."""
    from agent_mirror.memory_index import HOOK_OUTPUT_BUDGET, needed, print_blocks

    lines = setup.splitlines()
    printed = counter.count if counter is not None else 0
    timing = timing_room(log, names)
    cap = HOOK_OUTPUT_BUDGET - printed - timing - NOTES_MIN - HELD_LINE
    kept, routine, other, warnings, used = [], {}, 0, 0, 0
    for line in lines:
        kind = routine_kind(line)
        if kind:
            routine[kind] = routine.get(kind, 0) + 1
        elif used + len(line) + 1 <= cap:
            kept.append(line)
            used += len(line) + 1
        else:  # only when the lines that are kept would otherwise pass the ceiling
            other += 1
            warnings += 1 if line.startswith(NOTICE) else 0
    routine_size = sum(len(x) + 1 for x in lines if routine_kind(x))
    summary = held_line(routine, other, warnings)
    summary_size = len(summary) + 1 if summary else 0
    avail = HOOK_OUTPUT_BUDGET - printed - used - timing
    want = min(sum(len(x) + 1 for _, block in gathered for x in block), BOX_NOTES_RESERVE)
    least = needed(store, names, args, key="least")  # every index line with its complete title and file name
    box = min(want, max(min(want, NOTES_MIN), avail - least - summary_size))
    rest = avail - box
    show_routine = bool(routine) and not other and rest - routine_size >= needed(store, names, args)
    if show_routine:
        summary, summary_size = None, routine_size
    print_blocks(store, names, runtime, args, log, max(0, rest - summary_size), skipped)
    for line in lines if show_routine else kept:
        out(line)
    if summary:
        out(summary)
    log.timing_limit = timing
    return max(0, HOOK_OUTPUT_BUDGET - (counter.count if counter is not None else 0) - timing)


def timing_room(log, names):
    """Characters to keep for the timing line: its length with the steps so far and one memory index step per
    project still to come, at most TIMING_BUDGET."""
    from agent_mirror.steplog import log_path

    where = " (%s)" % tilde(log_path(log.plat))
    later = sum(len("; memory index (%s) 000.0 s" % p) for p in names)
    return min(TIMING_BUDGET, len("timing: ") + len(log.summary()) + later + len(where) + 20)


def routine_kind(line):
    """The ROUTINE prefix a line starts with (without its trailing space), or None."""
    return next((p.strip() for p in ROUTINE if line.startswith(p)), None)


def held_line(routine, other=0, warnings=0):
    """The one line that says what was left out to stay within the hook output limit, or None."""
    n = sum(routine.values())
    if not n and not other:
        return None
    parts = []
    if n:
        kinds = ", ".join("%d %s" % (c, k) for k, c in sorted(routine.items(), key=lambda x: (-x[1], x[0])))
        parts.append("%d routine line%s (%s)" % (n, "" if n == 1 else "s", kinds))
    if other:
        parts.append(
            "%d other line%s past the limit, %d of them warnings" % (other, "" if other == 1 else "s", warnings)
        )
    text = (
        "agent-mirror: left out here to keep this hook's output within Claude Code's limit: %s; `agent-mirror "
        "probe` shows each step's status" % "; ".join(parts)
    )
    return short(text, HELD_LINE - 1)


def print_index_lines(store, d, names):
    """The memory index path of each project (and its data pointers file), and the note for several projects."""
    if not names:
        out("memory index: none (no project matched; stores live under %s)" % store.path("memory"))
    for project in names:
        print_memory_index(store, project)
    if d.mode == "scan" and len(names) > 1:
        out(
            "note: the session runs above %d projects. Claude may key its memory to %s, which is linked "
            "to none of them (UNVERIFIED how Claude picks the folder); read the memory index files listed above"
            % (len(names), d.start)
        )


def cmd_session_start(args, ctx):
    store = ctx.require_store()
    runtime = detect_runtime()
    log = StepLog(ctx.plat, "session-start", runtime)
    # a cloud runtime counts what it prints: the hook output that reaches the model is capped (see the module doc)
    counter = None
    if runtime in CLOUD_RUNTIMES:
        from agent_mirror.memory_index import HOOK_OUTPUT_BUDGET

        counter = CountingStdout.install()
        counter.limit(PREAMBLE_BUDGET, HOOK_OUTPUT_BUDGET - TAIL_MIN - HELD_LINE - INDEX_MIN)
    rc, handed_off = 0, False
    try:
        rc, handed_off = _session_start(args, ctx, store, runtime, log, counter)
        return rc
    finally:
        if counter is not None:
            counter.release()
        if not handed_off and not args.dry_run:
            path = log.write()
            if runtime in CLOUD_RUNTIMES:
                out(timing_line(log, path, getattr(log, "timing_limit", TIMING_BUDGET)))
        if counter is not None:
            counter.remove()


def _session_start(args, ctx, store, runtime, log, counter=None):
    """(exit code, True when a re-run with the updated tool did the work)."""
    out("agent-mirror %s session-start: runtime %s, store %s" % (__version__, runtime, store.root))
    if args.dry_run:
        out("dry run: nothing will change")
    with log.step("store pull") as st:
        st.status = pull_store(store, args.timeout, args.dry_run)
    if runtime in CLOUD_RUNTIMES:

        def handoff():
            found = log.handoff()
            if counter is not None:
                found.update(counter.handoff())
            return found

        with log.step("tool update"):
            rc = self_update(store, args.timeout, args.dry_run, handoff=handoff)
        if rc is not None:
            return rc, True
        # where the memory folder of the session's project folder points before anything here links it: what Claude
        # Code found when it started (memory_index.plan_blocks)
        from agent_mirror.memory_index import link_snapshot

        snapshot = link_snapshot(ctx)
        from agent_mirror.bootstrap import repair_drift

        repair_drift(ctx, store, args, log)
        if (args.agent or agent_for_runtime(runtime)) == "claude":
            from agent_mirror.hooks import repair_missing

            repair_missing(ctx, runtime, args.dry_run, log)  # a machine set up before the Stop hook existed
            from agent_mirror.pluginlink import repair as repair_plugin_link

            repair_plugin_link(ctx, runtime, args.dry_run, log)  # a machine set up before the plugin link existed
    d = discover_projects(ctx, args.project, args.project_path)
    d.report()
    names = d.names()
    rc = 0
    gathered = []
    if runtime in CLOUD_RUNTIMES:
        from agent_mirror.box.notes import gather_notes, print_notes

        # The box listing and the setup work run first with their output kept back, so that every part of what is
        # printed next is known before the memory index blocks are sized. The index is then printed as early as it
        # can be: right after the discovery lines, before the setup lines. Should the output ever pass Claude Code's
        # cap, the model gets only its first 2,000 characters, and those then start with the index.
        gathered = gather_notes(ctx, store, d.matched, runtime, args, log)
        setup = io.StringIO()
        try:
            with contextlib.redirect_stdout(setup):
                rc = _setup_work(ctx, store, d, runtime, args, log)
        except BaseException:
            sys.stdout.write(setup.getvalue())  # what the setup work printed before it failed
            raise
        if counter is not None:
            counter.release()
        print_index_lines(store, d, names)
        from agent_mirror.memory_index import plan_blocks

        shown, notes, skipped = plan_blocks(store, names, runtime, args, snapshot)
        for line in notes:
            out(line)
        box_room = _print_index_and_setup(
            store, shown, runtime, args, log, counter, setup.getvalue(), gathered, skipped
        )
    else:
        out("local runtime: only the store pull runs")
    from agent_mirror.box.unsent import session_start_baselines

    session_start_baselines(store, d.matched, runtime, args.dry_run)  # after the setup work: what `box unsent` counts
    if runtime in CLOUD_RUNTIMES:
        print_notes(gathered, box_room)
    else:
        print_index_lines(store, d, names)
        from agent_mirror.box.owners import session_start_push_check

        session_start_push_check(ctx, store, d.matched, args, log)
    return rc, False
