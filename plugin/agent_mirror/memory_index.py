"""A project's memory index (memory/<project>/MEMORY.md in the store): its size against Claude Code's loader
limits, and the copy of it that a cloud session start prints.

Claude Code loads <claude home>/projects/<slug>/memory/MEMORY.md into the model's context when a session starts,
and agent-mirror links that folder to the store. In a real Claude Code on the web session the model had no index in
its context although the store, the link and every memory file were there: the vendor starts Claude Code on its
cached machine before the session exists, and the SessionStart hook made the link minutes later, once the clone's
path was known. Resumed sessions on fresh machines, where the link had existed for hours, had no index either, and
why is not known. So the fix does not depend on the harness: on a cloud runtime session-start prints the index
itself (print_blocks), one delimited block per project, as soon as the projects are known and before the session's
setup work, so that it leads the output. Only the index is printed, never the
body of a memory file. (Cloud bootstrap also makes the links during setup now; see bootstrap.py.)

The limits, named here and used by doctor, sync and the cloud block:

    LOADER_MAX_BYTES, LOADER_MAX_LINES
        Claude Code's loader limits for MEMORY.md. Its memory reference (code.claude.com/docs/en/memory, "How it
        works") says "the first 200 lines or 25KB of MEMORY.md, whichever comes first, load at session start", and
        that everything past the limit is dropped. A developer machine warned "MEMORY.md is 25.9KB (limit:
        24.4KB) ... N lines were cut off": 24.4 KiB is 25,000 bytes, so 25KB is read as 25,000 bytes. How the
        loader behaves on a cloud machine is UNVERIFIED.
    HOOK_OUTPUT_CAP, HOOK_OUTPUT_BUDGET
        Claude Code's hooks reference (code.claude.com/docs/en/hooks, "JSON output") caps a hook's plain stdout at
        10,000 characters, measured whole. Over the cap it saves the output to a file and gives Claude only the
        file's path and a preview of up to the first 2,000 characters, without asking Claude to read the file.
        HOOK_OUTPUT_BUDGET is what a cloud session-start allows itself for everything it prints, below the cap with
        room to spare (it counts Python characters; the margin also covers characters the harness may count as
        two), so that nothing it prints, and least of all the index, ends up in a file the model never reads.

The block (render_block): a first line that says what it is (project, file, number of lines, and where the memory
files it names are), the index lines indented by two spaces, an optional note, and an end line. Both delimiter
lines start at the left edge with three "=" and carry a token made from the index's content; an index line is
always indented and never holds three "=" in a row, so no text in the index can close the block early. Control
characters are replaced with spaces, and values of environment variables whose names look secret with ***.

Fitting a block to its budget is deterministic, and a line is never cut inside its `[Title](file.md)` part: the file
name is what the model needs to open a memory. Each line `- [Title](file.md): summary` has a smallest form, the
complete `- [Title](file.md)`, and only its summary is cut, at a word, marked " [...]", down to nothing. Room is
shared by need: every line first gets its title and file name, then what is left goes to the summaries by
water-filling (a short summary stays whole, long ones are cut to one common summary length; no line is longer than
LINE_MAX characters unless its title and file name alone are). Only when the titles and file names alone do not
fit, the lines from some point on show only their file name (`- file.md`), and only when even those do not fit are
the last lines left out. A line in another form (free text, a heading, a link with brackets that do not pair) is cut
at a word, to no less than FREE_MIN characters, or FREE_SMALL in the last resort; the first link of a line with
several is its title part. Whenever anything was cut or left out, the block's last line before its end says what,
as an instruction: "This copy is shortened (...). Before starting work, read the full index: <path>". A block whose
share of the budget has no room for a single line (many projects in one session) is replaced by one line naming
the index file, and by nothing when even that line does not fit (the path line printed before it names the file).
"""

import hashlib
import os
import re

from agent_mirror.runtime import CLOUD_RUNTIMES
from agent_mirror.util import out, scrub, short, warn

INDEX_NAME = "MEMORY.md"
LOADER_MAX_BYTES = 25000  # Claude Code loads at most this much of MEMORY.md ("25KB"; documented and observed)
LOADER_MAX_LINES = 200  # and at most this many lines (documented)
HOOK_OUTPUT_CAP = 10000  # characters of a hook's plain stdout Claude Code adds to the context (documented)
HOOK_OUTPUT_BUDGET = 9000  # characters for everything a cloud session-start prints, below the cap
LINE_MAX = 200  # no printed index line is longer, unless its `- [Title](file.md)` part alone is
SUMMARY_MIN = 12  # a cut summary keeps at least this many characters besides the marker, or is dropped
FREE_MIN = 60  # a line in another form keeps at least this many characters
FREE_SMALL = 30  # ... and this many in the last resort, where linked lines show only their file name
MARK = " [...]"  # where a line was cut
INDENT = "  "
TOKEN_CHARS = 8
SETTING = "print_memory_index"  # store.json: {"cloud": {"print_memory_index": false}} turns the block off
LIMITS_TEXT = "Claude Code's loader limits for MEMORY.md (%s bytes or %d lines, whichever comes first)" % (
    format(LOADER_MAX_BYTES, ","),
    LOADER_MAX_LINES,
)
REMEDY = "keep each index line to one short line and move detail into the memory file"
LINK_RX = re.compile(r"^\s*[-*+]\s*\[([^\]]*)\]\(([^)\s]*)\)")


# reading and measuring -----------------------------------------------------------------------------------


def index_path(store, project):
    return store.path("memory", store.memory_project(project), INDEX_NAME)


def read_index(path):
    """(raw bytes, text) of an index file, or (None, None) when there is none."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None, None
    return data, data.decode("utf-8", "replace")


def line_title(line):
    """The title of an index line (`- [Title](file.md): summary`), else the line's start."""
    m = LINK_RX.match(line)
    if m and m.group(1).strip():
        return " ".join(m.group(1).split())
    return short(line.strip(), 60)


def measure(path):
    """{"path", "bytes", "lines", "over", "longest": [(title, characters)]} for an index file, or None."""
    data, text = read_index(path)
    if data is None:
        return None
    lines = text.splitlines()
    ranked = sorted(((len(ln), i) for i, ln in enumerate(lines) if ln.strip()), key=lambda x: (-x[0], x[1]))
    return {
        "path": path,
        "bytes": len(data),
        "lines": len(lines),
        "over": len(data) > LOADER_MAX_BYTES or len(lines) > LOADER_MAX_LINES,
        "longest": [(line_title(lines[i]), n) for n, i in ranked[:3]],
    }


def size_text(info):
    """'26,323 bytes and 230 lines'."""
    return "%s byte%s and %s line%s" % (
        format(info["bytes"], ","),
        "" if info["bytes"] == 1 else "s",
        format(info["lines"], ","),
        "" if info["lines"] == 1 else "s",
    )


def longest_text(info):
    shown = ['"%s" (%d characters)' % (short(title, 60), n) for title, n in info["longest"]]
    return ", ".join(shown) if shown else "none"


def store_indexes(store):
    """[(memory folder name, index path)] for every memory folder of the store that has an index."""
    root = store.path("memory")
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    found = []
    for name in names:
        path = os.path.join(root, name, INDEX_NAME)
        if not name.startswith((".", "_")) and os.path.isfile(path):
            found.append((name, path))
    return found


def doctor_lines(store):
    """doctor: one line per memory index, and a PROBLEM line for each one over the loader limits."""
    lines = ["memory indexes (%s):" % LIMITS_TEXT]
    indexes = store_indexes(store)
    if not indexes:
        lines.append("  (no memory/<project>/%s in the store)" % INDEX_NAME)
    for name, path in indexes:
        info = measure(path)
        if info is None:
            continue
        lines.append("  %s: %s" % (name, size_text(info)))
        if info["over"]:
            lines.append(
                "    PROBLEM  memory/%s/%s has %s, over the loader limits: Claude Code drops everything past the "
                "limit when a session starts. Longest lines: %s. To fix it: %s"
                % (name, INDEX_NAME, size_text(info), longest_text(info), REMEDY)
            )
    return lines


def sync_warning(store):
    """One line naming every index over the loader limits, or None (sync on a developer machine)."""
    over = []
    for name, path in store_indexes(store):
        info = measure(path)
        if info and info["over"]:
            over.append("memory/%s/%s has %s" % (name, INDEX_NAME, size_text(info)))
    if not over:
        return None
    return (
        "a memory index is over %s: %s. Claude Code drops everything past the limit when a session starts. To fix "
        "it: %s (`agent-mirror doctor` names the longest lines)" % (LIMITS_TEXT, "; ".join(over), REMEDY)
    )


# the block ------------------------------------------------------------------------------------------------


def clean_line(line, env=None):
    """An index line as data: control characters become spaces, no three '=' in a row, secret values hidden."""
    kept = "".join(c if c.isprintable() else " " for c in str(line))
    kept = re.sub(r"={3,}", "==", kept)
    return scrub(kept, env).rstrip()


def shorten(text, limit):
    """text cut to at most limit characters at a word boundary, marked with MARK; unchanged when it fits."""
    if len(text) <= limit:
        return text
    room = max(1, limit - len(MARK))
    cut = text[:room]
    space = cut.rfind(" ")
    if space >= room // 2:
        cut = cut[:space]
    return cut.rstrip() + MARK


def parts(line):
    """(head, rest, file form) of a `- [Title](file.md): summary` line, or None for a line in another form. head is
    the line up to the end of its first link, rest the summary after it, file form `- file.md`."""
    m = LINK_RX.match(line)
    if not m:
        return None
    head, target = line[: m.end()], m.group(2)
    small = "- %s" % target if target else shorten(head, FREE_SMALL)
    return head, line[m.end() :], small


class Line:
    """One index line and the forms it can be printed in."""

    def __init__(self, text):
        self.text = text
        p = parts(text)
        self.linked = p is not None
        if p:
            self.head, self.rest, self.small = p
            low = len(self.head)
        else:
            self.head, self.rest = shorten(text, FREE_MIN), ""
            self.small = shorten(text, FREE_SMALL)
            low = len(self.head)
        self.low = low  # the smallest allocation of the first tier: the complete title and file name
        self.high = max(low, min(len(text), LINE_MAX))  # what it gets when room is plentiful

    def form(self, room):
        """The line in at most `room` characters (room >= self.low)."""
        if len(self.text) <= room:
            return self.text
        if not self.linked:
            return shorten(self.text, room)
        left = room - len(self.head)
        if left >= len(MARK) + SUMMARY_MIN and self.rest.strip():
            return self.head + shorten(self.rest, left)
        return self.head


def cost(lines):
    """Characters a list of index lines takes once printed (indent and newline included)."""
    return sum(len(INDENT) + len(x) + 1 for x in lines)


def counts(items, shown, small=0, hidden=0):
    """The stats of a fit: shortened (lines of the first tier that differ), summaries_cut, titled (a linked line
    printed as its title and file name only), by_file, hidden."""
    first = len(shown) - small
    summaries = titled = free = 0
    for line, form in zip(items[:first], shown[:first]):
        if form == line.text:
            continue
        if line.linked:
            summaries += 1
            titled += 1 if form == line.head else 0
        else:
            free += 1
    return {
        "shortened": summaries + free,
        "summaries_cut": summaries,
        "free_cut": free,
        "titled": titled,
        "by_file": small,
        "hidden": hidden,
        "summaries": sum(1 for x in items if x.linked and x.rest.strip()),
    }


def fit(lines, room):
    """(shown lines, stats) for index lines in `room` characters (see the module doc for the order)."""
    items = [Line(x) for x in lines]
    n = len(items)
    if cost([x.head for x in items]) <= room:
        # water-filling over the summaries: the largest common level such that every line gets its title and file
        # name plus min(its summary, level)
        lo, hi = 0, max([x.high - x.low for x in items] or [0])
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if sum(len(INDENT) + x.low + min(x.high - x.low, mid) + 1 for x in items) <= room:
                lo = mid
            else:
                hi = mid - 1
        shown = [x.form(x.low + min(x.high - x.low, lo)) for x in items]
        return shown, counts(items, shown)
    heads = [x.form(x.low) for x in items]
    smalls = [x.small for x in items]
    head_sum = [0]
    for x in heads:
        head_sum.append(head_sum[-1] + cost([x]))
    tail = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        tail[i] = tail[i + 1] + cost([smalls[i]])
    for k in range(n, -1, -1):  # the first k lines with title and file name, the rest by file name only
        if head_sum[k] + tail[k] <= room:
            shown = heads[:k] + smalls[k:]
            return shown, counts(items, shown, small=n - k)
    shown, used = [], 0
    for x in smalls:
        if used + cost([x]) > room:
            break
        shown.append(x)
        used += cost([x])
    return shown, counts(items, shown, small=len(shown), hidden=n - len(shown))


def note_line(stats, path):
    """The instruction printed when anything was cut or left out; None when nothing was."""
    found = []
    if stats["summaries_cut"]:
        found.append("%d of %d summaries cut at a word, marked%s" % (stats["summaries_cut"], stats["summaries"], MARK))
    if stats["free_cut"]:
        found.append("%d other line%s cut" % (stats["free_cut"], "" if stats["free_cut"] == 1 else "s"))
    if stats["by_file"]:
        found.append("%d line%s showing only the file name" % (stats["by_file"], "" if stats["by_file"] == 1 else "s"))
    if stats["hidden"]:
        found.append("the last %d line%s not listed" % (stats["hidden"], "" if stats["hidden"] == 1 else "s"))
    if not found:
        return None
    return "agent-mirror: This copy is shortened (%s). Before starting work, read the full index: %s" % (
        "; ".join(found),
        path,
    )


def block_token(project, path, text):
    digest = hashlib.sha256(("%s\0%s\0%s" % (project, path, text)).encode("utf-8", "replace")).hexdigest()
    return digest[:TOKEN_CHARS]


def render_block(project, path, budget, env=None):
    """(printed lines, stats) for one project's index within `budget` characters, or (None, reason).

    stats: lines (index lines), shortened, summaries_cut, free_cut, titled, by_file, hidden, chars and bytes of the
    block, over (the loader limits), need (characters to print it with no cut but LINE_MAX) and least (characters
    to print every line with its complete title and file name)."""
    data, text = read_index(path)
    if data is None:
        return None, "no index"
    raw = [x for x in text.splitlines() if x.strip()]
    if not raw:
        return None, "empty index"
    name = clean_line(project, env)
    content = [clean_line(x, env) for x in raw]
    token = block_token(project, path, text)
    folder = os.path.dirname(path)
    begin = (
        "=== BEGIN agent-mirror memory index: project %s, %d line%s, %s. The memory files it names are in %s%s; "
        "read one when it is relevant [%s] ==="
        % (name, len(raw), "" if len(raw) == 1 else "s", path, folder, os.sep, token)
    )
    end = "=== END agent-mirror memory index: project %s [%s] ===" % (name, token)
    info = measure(path)
    cut = None
    if info and info["over"]:
        cut = (
            "agent-mirror: this index has %s, over %s, so Claude Code would cut it; the copy printed here is shortened "
            "to fit instead" % (size_text(info), LIMITS_TEXT)
        )
    # the note's room is kept only when a note is needed: its length for the fit it describes (a few rounds, as
    # less room can mean a longer note), else its longest form, so the fit never depends on the note itself
    n = len(raw)
    worst = note_line({"summaries_cut": n, "summaries": n, "free_cut": n, "by_file": n, "hidden": n}, path)
    fixed = sum(len(x) + 1 for x in [begin, end] + ([cut] if cut else []))
    items = [Line(x) for x in content]

    def with_note(forms):
        note = note_line(counts(items, forms), path)
        return fixed + cost(forms) + (len(note) + 1 if note else 0)

    need = with_note([x.form(x.high) for x in items])
    least = with_note([x.form(x.low) for x in items])
    shown, stats = fit(content, budget - fixed)
    reserve = 0
    for _ in range(4):
        note = note_line(stats, path)
        if note is None or len(note) + 1 <= reserve:
            break
        reserve = len(note) + 1
        shown, stats = fit(content, budget - fixed - reserve)
    else:
        shown, stats = fit(content, budget - fixed - len(worst) - 1)
    if shown:
        note = note_line(stats, path)
        lines = [begin] + ([cut] if cut else []) + [INDENT + x for x in shown] + ([note] if note else []) + [end]
    else:  # not even one title fits (many projects in one session): one line instead of an empty block
        lines = [
            "agent-mirror: the memory index of project %s (%d line%s) is not printed here, to keep the session start "
            "output within Claude Code's limit for hook output; read %s when the task needs it"
            % (name, len(raw), "" if len(raw) == 1 else "s", path)
        ]
        if len(lines[0]) + 1 > budget:
            lines = []  # no room even for that line: the memory index path line above names the file
    printed = "".join(x + "\n" for x in lines)
    stats.update(
        lines=len(raw),
        chars=len(printed),
        bytes=len(printed.encode("utf-8")),
        over=bool(info and info["over"]),
        need=need,
        least=least,
    )
    return lines, stats


def block_need(project, path, env=None, key="need"):
    """Characters the block needs to show every line whole up to LINE_MAX (key "need"), or with its complete title
    and file name (key "least"), with room for its note when a line is cut; 0 when there is no block."""
    lines, stats = render_block(project, path, 0, env)
    return stats[key] if lines is not None else 0


def allocate(needs, total):
    """Split `total` characters between blocks: each gets what it needs up to an equal share of what is left,
    and what one leaves unused goes to the others. Deterministic."""
    shares = [0] * len(needs)
    left = total
    order = sorted(range(len(needs)), key=lambda i: (needs[i], i))
    for pos, i in enumerate(order):
        shares[i] = min(needs[i], left // (len(needs) - pos))
        left -= shares[i]
    return shares


# the cloud session start ------------------------------------------------------------------------------------


ALWAYS, AUTO, NEVER = "always", "auto", "never"


def print_mode(store, args=None):
    """(mode, why) for the printed index: --no-memory-index, else store.json cloud.print_memory_index: "auto" (the
    default: print unless Claude Code's auto memory loads the index), true or "always" (always print; true was the
    default of 0.5.11 and 0.5.12), false or "never" (never print)."""
    if getattr(args, "no_memory_index", False):
        return NEVER, "--no-memory-index"
    try:
        cloud = store.meta().get("cloud")
    except (Exception, SystemExit):  # noqa: BLE001 (an unreadable store.json leaves the default)
        return AUTO, None
    value = cloud.get(SETTING) if isinstance(cloud, dict) else None
    text = value.strip().lower() if isinstance(value, str) else None
    if value is False or text in ("false", "never", "off", "no", "0"):
        return NEVER, "store.json cloud.%s is false" % SETTING
    if value is True or text in ("true", "always", "on", "yes", "1"):
        return ALWAYS, "store.json cloud.%s is true" % SETTING
    return AUTO, None


def auto_memory_forced(environ=None):
    """True when Claude Code's auto memory is forced on in this environment (CLAUDE_CODE_DISABLE_AUTO_MEMORY=0)."""
    from agent_mirror.recipes import AUTO_MEMORY_ON, AUTO_MEMORY_VAR

    return str((os.environ if environ is None else environ).get(AUTO_MEMORY_VAR, "")).strip() == AUTO_MEMORY_ON


def auto_memory_state(environ=None):
    """One line for doctor and probe on a cloud runtime: Claude Code's auto memory as this environment sets it."""
    from agent_mirror.recipes import AUTO_MEMORY_VAR

    environ = os.environ if environ is None else environ
    value = environ.get(AUTO_MEMORY_VAR)
    if auto_memory_forced(environ):
        return "auto memory (Claude Code): forced on (%s=0): Claude Code loads and maintains MEMORY.md itself" % (
            AUTO_MEMORY_VAR
        )
    why = "is not set" if value is None else "is %r, not 0" % short(value, 20)
    return (
        "auto memory (Claude Code): not forced on (%s %s): a hosted Claude Code session keeps it off; add %s=0 to the "
        "environment's variables (`agent-mirror cloud render` lists it)" % (AUTO_MEMORY_VAR, why, AUTO_MEMORY_VAR)
    )


def link_snapshot(ctx):
    """Where the memory folder of this session's project folder points, as the hook starts (before session-start
    links anything): {"folder", "link", "target"}. The project folder is the git root of the folder Claude Code runs
    in (CLAUDE_PROJECT_DIR, else the current folder), or that folder outside any repo (a session above several
    clones). Never raises."""
    from agent_mirror.install import memory_link_path
    from agent_mirror.links import is_linklike
    from agent_mirror.util import expand, git_toplevel

    try:
        start = os.path.realpath(expand(ctx.plat.env.get("CLAUDE_PROJECT_DIR") or os.getcwd()))
        folder = (git_toplevel(start, timeout=5) if os.path.isdir(start) else None) or start
        link, _ = memory_link_path(ctx, folder)
        target = os.path.realpath(link) if is_linklike(link) and os.path.exists(link) else None
        return {"folder": folder, "link": link, "target": target}
    except Exception:  # noqa: BLE001 (no snapshot: every index is printed)
        return None


def plan_blocks(store, names, runtime, args, snapshot, environ=None):
    """Which indexes a cloud session start prints, decided after the setup work and before anything is printed.

    Returns (projects to print, lines to print before the blocks, {project: step status} for the others). In the
    mode "auto", on a Claude runtime with auto memory forced on, a project's index is left to Claude Code when the
    memory folder of the session's project folder pointed at that project's memory before this session start (so it
    was there when Claude Code started); every other index is printed as the fallback, with one line saying why.
    Without auto memory forced on, every index is printed, with one line saying how to turn it on."""
    from agent_mirror.recipes import AUTO_MEMORY_VAR
    from agent_mirror.util import norm, tilde

    mode, why = print_mode(store, args)
    if mode == NEVER:
        return [], [], dict((p, "skipped (%s)" % why) for p in names)
    if mode == ALWAYS or runtime != "claude-cloud" or args.dry_run or not names:
        return list(names), [], {}
    if not auto_memory_forced(environ):
        hint = "agent-mirror: Claude Code's auto memory is off here; %s=0 in the environment turns it on" % (
            AUTO_MEMORY_VAR
        )
        return list(names), [hint], {}
    store_of = dict((p, norm(os.path.realpath(store.memory_store(p)))) for p in names)
    before = (snapshot or {}).get("target")
    loaded = [p for p in names if before and store_of[p] == norm(before)]
    now = None
    if snapshot and os.path.exists(snapshot["link"]):
        now = norm(os.path.realpath(snapshot["link"]))
    lines, skipped, printed, late, unlinked = [], {}, [], [], []
    for p in names:
        if p in loaded:
            lines.append(
                "memory index of %s: not printed here; Claude Code's auto memory loads it (%s=0) through %s"
                % (p, AUTO_MEMORY_VAR, tilde(snapshot["link"]))
            )
            info = measure(index_path(store, p))
            if info and info["over"]:
                lines.append(
                    "warning: the memory index of %s has %s, over %s: Claude Code drops everything past the limit. "
                    "To fix it: %s (`agent-mirror doctor` names the longest lines)"
                    % (p, size_text(info), LIMITS_TEXT, REMEDY)
                )
            skipped[p] = "skipped (Claude Code's auto memory loads it)"
            continue
        printed.append(p)
        (late if now and now == store_of[p] else unlinked).append(p)
    folder = (snapshot or {}).get("folder", "?")
    if late:
        lines.append(
            "agent-mirror: the memory folder of this session's folder %s was linked just now, after Claude Code "
            "started, so its auto memory may not have the index of %s this time; it is printed below"
            % (folder, ", ".join(late))
        )
    if unlinked:
        lines.append(
            "agent-mirror: Claude Code's auto memory is forced on, but this session's folder %s is not linked to the "
            "memory of %s (a session above several clones has none linked), so %s printed below"
            % (folder, ", ".join(unlinked), "that index is" if len(unlinked) == 1 else "those indexes are")
        )
    return printed, lines, skipped


def needed(store, names, args, key="need"):
    """Characters the blocks of these projects need (block_need; 0 in a dry run)."""
    try:
        if args.dry_run:
            return 0
        return sum(block_need(p, index_path(store, p), key=key) for p in names)
    except Exception:  # noqa: BLE001 (print_blocks reports the problem)
        return 0


def print_blocks(store, names, runtime, args, log, budget, skipped=None):
    """Cloud session start: print each project's memory index (never a memory file's body) in `budget` characters
    in all; record a step for each project in `skipped` ({project: status}) without printing it. One step per
    project in the step log, with the bytes printed and the lines shortened. Never raises."""
    if runtime not in CLOUD_RUNTIMES:
        return
    try:
        for project, status in sorted((skipped or {}).items()):
            with log.step("memory index (%s)" % project) as st:
                st.status = status
        if names:
            _print_blocks(store, names, args, log, budget)
    except Exception as exc:  # noqa: BLE001 (never fail the session)
        warn(
            "could not print the memory index: %s; the session goes on (read the index files named above)" % short(exc)
        )


def _print_blocks(store, names, args, log, budget):
    paths = [index_path(store, p) for p in names]
    if args.dry_run:
        for project, path in zip(names, paths):
            with log.step("memory index (%s)" % project) as st:
                out("would print the memory index of %s (%s)" % (project, path))
                st.status = "skipped (dry run)"
        return
    needs = [block_need(p, path) for p, path in zip(names, paths)]
    shares = allocate(needs, budget)
    for project, path, share in zip(names, paths, shares):
        with log.step("memory index (%s)" % project) as st:
            lines, stats = render_block(project, path, share)
            if lines is None:
                st.status = "skipped (%s)" % stats
                continue
            if not lines:
                st.status = "skipped (no room left in the hook output)"
                continue
            for line in lines:
                out(line)
            st.extra.update(
                printed_bytes=stats["bytes"],
                lines_shortened=stats["shortened"],
                summaries_cut=stats["summaries_cut"],
                lines_by_title=stats["titled"],
                lines_by_file_name=stats["by_file"],
                lines_not_shown=stats["hidden"],
            )
