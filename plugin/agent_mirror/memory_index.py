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

Fitting a block to its budget is deterministic: every index line is kept and cut to a per-line limit at a word
boundary, marked " [...]" (200 characters, then lower limits while the block does not fit); as a last resort the
lines from some point on are listed by title only, and only when even the titles do not fit are the last ones left
out. The block's note always says how many lines were shortened, listed by title only or left out, and that the full
index is at its path. A block whose share of the budget has no room for a single line (many projects in one
session) is replaced by one line naming the index file, and by nothing when even that line does not fit (the path
line printed before it names the file).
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
LINE_LIMITS = (200, 160, 120, 100, 80, 60)  # per-line limits, tried in this order
TITLE_LIMIT = 60  # an index line listed by title only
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


def title_form(line):
    """The shortest form that still names the memory: `- [Title](file.md)`, never longer than the cut line."""
    cut = shorten(line, LINE_LIMITS[-1])
    m = LINK_RX.match(line)
    if not m:
        return shorten(line, TITLE_LIMIT) if len(shorten(line, TITLE_LIMIT)) < len(cut) else cut
    target = m.group(2)
    room = TITLE_LIMIT - len(target) - len("- []()")
    if room < 8:
        form = shorten("- [%s](%s)" % (m.group(1).strip(), target), TITLE_LIMIT)
    else:
        form = "- [%s](%s)" % (shorten(" ".join(m.group(1).split()), room), target)
    return form if len(form) < len(cut) else cut


def cost(lines):
    """Characters a list of index lines takes once printed (indent and newline included)."""
    return sum(len(INDENT) + len(x) + 1 for x in lines)


def fit(lines, room):
    """(shown lines, stats) for index lines in `room` characters. stats: limit, shortened, titled, hidden."""
    n = len(lines)
    for limit in LINE_LIMITS:
        shown = [shorten(x, limit) for x in lines]
        if cost(shown) <= room:
            changed = sum(1 for a, b in zip(shown, lines) if a != b)
            return shown, {"limit": limit, "shortened": changed, "titled": 0, "hidden": 0}
    limit = LINE_LIMITS[-1]
    full = [shorten(x, limit) for x in lines]
    titles = [title_form(x) for x in lines]
    head = [0]
    for x in full:
        head.append(head[-1] + cost([x]))
    tail = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        tail[i] = tail[i + 1] + cost([titles[i]])
    for k in range(n, -1, -1):  # the first k lines cut, the rest by title (each title is at most its cut line)
        if head[k] + tail[k] <= room:
            changed = sum(1 for a, b in zip(full[:k], lines[:k]) if a != b)
            return full[:k] + titles[k:], {"limit": limit, "shortened": changed, "titled": n - k, "hidden": 0}
    shown, used = [], 0
    for t in titles:
        if used + cost([t]) > room:
            break
        shown.append(t)
        used += cost([t])
    return shown, {"limit": limit, "shortened": 0, "titled": len(shown), "hidden": n - len(shown)}


def note_line(stats, total, path):
    """The line that says what was shortened and where the full index is; None when nothing was."""
    if not (stats["shortened"] or stats["titled"] or stats["hidden"]):
        return None
    parts = []
    if stats["shortened"]:
        parts.append(
            "%d of %d lines were cut to at most %d characters at a word, marked%s"
            % (stats["shortened"], total, stats["limit"], MARK)
        )
    if stats["titled"]:
        which = "first" if stats["hidden"] else "last"
        parts.append(
            "the %s %d %s listed by title only" % (which, stats["titled"], "is" if stats["titled"] == 1 else "are")
        )
    if stats["hidden"]:
        parts.append(
            "the last %d %s not listed here" % (stats["hidden"], "line is" if stats["hidden"] == 1 else "lines are")
        )
    return "agent-mirror: to fit the session start output, %s. The full index is %s" % ("; ".join(parts), path)


def block_token(project, path, text):
    digest = hashlib.sha256(("%s\0%s\0%s" % (project, path, text)).encode("utf-8", "replace")).hexdigest()
    return digest[:TOKEN_CHARS]


def render_block(project, path, budget, env=None):
    """(printed lines, stats) for one project's index within `budget` characters, or (None, reason).

    stats: lines (index lines), shortened, titled, hidden, limit, chars and bytes of the block, over (the loader
    limits)."""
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
    # the note's room is kept only when a note is needed, and then for its longest form, so the fit never depends
    # on the note's own length
    n = len(raw)
    worst = max(  # lines are cut and listed by title, or listed by title and left out, never all three
        note_line({"limit": LINE_LIMITS[0], "shortened": n, "titled": n, "hidden": 0}, n, path),
        note_line({"limit": LINE_LIMITS[0], "shortened": 0, "titled": n, "hidden": n}, n, path),
        key=len,
    )
    fixed = sum(len(x) + 1 for x in [begin, end] + ([cut] if cut else []))
    full = [shorten(x, LINE_LIMITS[0]) for x in content]
    need = fixed + cost(full) + (len(worst) + 1 if full != content else 0)
    shown, stats = fit(content, budget - fixed)
    if stats["shortened"] or stats["titled"] or stats["hidden"]:
        shown, stats = fit(content, budget - fixed - len(worst) - 1)
    if shown:
        note = note_line(stats, len(raw), path)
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
    )
    return lines, stats


def block_need(project, path, env=None):
    """Characters the block needs to show every line at the first per-line limit (with room for its note when a
    line is cut), or 0 when there is no block."""
    lines, stats = render_block(project, path, 0, env)
    return stats["need"] if lines is not None else 0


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


def enabled(store):
    """(True, None) unless store.json sets cloud.print_memory_index to false; then (False, why)."""
    try:
        cloud = store.meta().get("cloud")
    except (Exception, SystemExit):  # noqa: BLE001 (an unreadable store.json leaves the default)
        return True, None
    value = cloud.get(SETTING) if isinstance(cloud, dict) else None
    if value is False or (isinstance(value, str) and value.strip().lower() in ("false", "off", "no", "0")):
        return False, "store.json cloud.%s is false" % SETTING
    return True, None


def needed(store, names, args):
    """Characters the blocks of these projects need to be shown whole (0 when none would be printed)."""
    try:
        on, _ = enabled(store)
        if not on or getattr(args, "no_memory_index", False) or args.dry_run:
            return 0
        return sum(block_need(p, index_path(store, p)) for p in names)
    except Exception:  # noqa: BLE001 (print_blocks reports the problem)
        return 0


def print_blocks(store, names, runtime, args, log, budget):
    """Cloud session start: print each project's memory index (never a memory file's body) in `budget` characters
    in all. One step per project in the step log, with the bytes printed and the lines shortened. Never raises."""
    if runtime not in CLOUD_RUNTIMES or not names:
        return
    try:
        _print_blocks(store, names, args, log, budget)
    except Exception as exc:  # noqa: BLE001 (never fail the session)
        warn(
            "could not print the memory index: %s; the session goes on (read the index files named above)" % short(exc)
        )


def _print_blocks(store, names, args, log, budget):
    on, why = enabled(store)
    if getattr(args, "no_memory_index", False):
        on, why = False, "--no-memory-index"
    paths = [index_path(store, p) for p in names]
    if not on or args.dry_run:
        for project, path in zip(names, paths):
            with log.step("memory index (%s)" % project) as st:
                if not on:
                    st.status = "skipped (%s)" % why
                else:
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
                lines_by_title=stats["titled"],
                lines_not_shown=stats["hidden"],
            )
