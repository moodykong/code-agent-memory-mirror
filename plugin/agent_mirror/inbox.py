"""Inbox branches: cloud sessions push there, never to the store's main branch.

A cloud session holds a token that can push to the store. With "cloud_push": "inbox"
(the default) its commits go to refs/heads/inbox/<runtime>-<machine id>. A developer
machine's sync then:

  - applies changes under memory/ automatically (new files, files main has not touched,
    union-merged MEMORY.md indexes; a both-sides change keeps main's file and saves the
    branch's version next to it as <stem>.from-<branch>.md; main holding a version the
    branch itself wrote, from an earlier apply, is not a change of main's),
  - blocks a branch whose memory changes trip the secret scan,
  - NEVER applies anything outside memory/ (instructions, skills, projects, store.json);
    those are held for `agent-mirror review`,
  - deletes a branch once everything on it was handled.

Why: a cloud session must not be able to change the instructions or runbooks that a local
agent with real credentials will follow. The cost: memory written in a cloud session reaches
other machines only after a developer machine syncs.
"""

import hashlib
import os
import shutil
import socket
import subprocess
import time

from agent_mirror.runtime import CLOUD_RUNTIMES, detect_runtime
from agent_mirror.platforms import current
from agent_mirror.util import err, git, out, run, short, warn

PREFIX = "inbox/"
ID_FILE = "agent-mirror-machine-id"


# git helpers ------------------------------------------------------------------------------------


def upstream_parts(root, timeout):
    rc, up, _ = git(root, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], timeout)
    up = up.strip()
    if rc != 0 or "/" not in up:
        return None, None
    remote, _, branch = up.partition("/")
    return remote, branch


def show_bytes(root, rev, path):
    try:
        proc = subprocess.run(
            ["git", "-C", root, "show", "%s:%s" % (rev, path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def read_bytes(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def ident(root, timeout):
    rc, email, _ = git(root, ["config", "user.email"], timeout)
    if rc != 0 or not email.strip():
        return ["-c", "user.name=agent-mirror", "-c", "user.email=agent-mirror@localhost"]
    return []


def path_versions(root, base, ref, timeout):
    """{path: set of blob ids}: every version of every path that a commit in base..ref wrote."""
    args = ["log", "--raw", "--no-abbrev", "--no-renames", "-z", "--format=", "%s..%s" % (base, ref)]
    rc, text, _ = git(root, args, timeout)
    found = {}
    if rc != 0:
        return found
    tokens = text.split("\0")
    i = 0
    while i < len(tokens):
        tok = tokens[i].lstrip("\n")
        i += 1
        if not tok.startswith(":") or i >= len(tokens):
            continue
        fields, path = tok.split(), tokens[i]
        i += 1
        if len(fields) >= 4 and fields[3].strip("0"):
            found.setdefault(path, set()).add(fields[3])
    return found


def tree_entries(root, rev, timeout):
    """{path: (mode, blob id)} for every file in rev's tree."""
    rc, text, _ = git(root, ["ls-tree", "-r", "-z", "--full-tree", rev], timeout)
    found = {}
    if rc != 0:
        return found
    for rec in text.split("\0"):
        head, sep, path = rec.partition("\t")
        parts = head.split()
        if sep and len(parts) == 3:
            found[path] = (parts[0], parts[2])
    return found


def own_copies(paths, versions, entries):
    """The paths whose version in `entries` (a tree) is one that `versions` (path_versions of a branch) holds.

    An inbox apply copies a branch's version of a file onto main as a new commit that is not part of the
    branch's history. Seen from the branch's merge base, main then "changed" that file, although it holds
    nothing but an earlier (or the same) version of the branch's own. Such a path is no conflict.
    """
    return set(p for p in paths if p in entries and entries[p][1] in versions.get(p, ()))


def commit_paths(root, paths, message, timeout):
    if not paths:
        return False
    git(root, ["add", "-A", "--"] + paths, timeout)
    rc, _, _ = git(root, ["diff", "--cached", "--quiet", "--"] + paths, timeout)
    if rc != 1:
        return False
    rc, _, stderr = git(root, ident(root, timeout) + ["commit", "--quiet", "-m", message, "--"] + paths, timeout)
    if rc != 0:
        err("git commit failed: %s" % short(stderr))
        return False
    return True


# the cloud side -----------------------------------------------------------------------------------


def machine_id(gitdir):
    path = os.path.join(gitdir, ID_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            value = fh.read().strip()
        if value:
            return value
    except OSError:
        pass
    seed = "%s %.6f %d" % (socket.gethostname(), time.time(), os.getpid())
    value = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(value + "\n")
    except OSError:
        pass
    return value


def branch_for(runtime, gitdir):
    return "%s%s-%s" % (PREFIX, runtime, machine_id(gitdir))


def push_to_inbox(root, gitdir, runtime, timeout, dry_run):
    remote, main = upstream_parts(root, timeout)
    if not remote:
        warn("the store has no upstream branch; the commit stays local")
        return 0
    name = branch_for(runtime, gitdir)
    if dry_run:
        out("would push the local commits to %s on %s (never to %s)" % (name, remote, main))
        return 0
    git(root, ["fetch", "--quiet", remote, main], timeout)
    rc, ahead, _ = git(root, ["rev-list", "--count", "%s/%s..HEAD" % (remote, main)], timeout)
    if rc != 0 or ahead.strip() in ("", "0"):
        out("nothing new for the inbox")
        return 0
    # only this machine writes this branch, so replacing it after a rebase is safe; main is never pushed
    rc, _, stderr = git(root, ["push", "--quiet", remote, "+HEAD:refs/heads/%s" % name], timeout)
    if rc != 0:
        warn(
            "push to %s failed (%s); the commit stays local, run sync again later"
            % (name, short(stderr or "no output"))
        )
        return 0
    out(
        "pushed %s commit(s) to %s on %s; a developer machine's sync applies the memory changes "
        "(a cloud session never pushes to %s)" % (ahead.strip(), name, remote, main)
    )
    return 0


def carry_onto_upstream(root, gitdir, runtime, timeout):
    """After `pull --rebase` failed in a cloud clone: put this clone's own changes in one commit on top of
    the upstream branch instead. Returns (True, what was done) or (False, why not; nothing changed).

    Why: a developer machine's sync copies a branch's memory files onto main as new commits outside the
    branch's history. Replaying the branch's commits one by one onto such a main conflicts as soon as a file
    was written twice, although main only holds an earlier version of the clone's own. Here the clone's
    latest version of each file it changed is taken whenever main's version is one the clone itself wrote.
    When main changed a memory file itself, main's version stays and the clone's is saved next to it as
    <stem>.from-<branch>.md (as a developer apply would do); MEMORY.md is union-merged. A conflict outside
    memory/ leaves everything as it was (the local copy is used, as before).
    """
    rc, up, _ = git(root, ["rev-parse", "--verify", "-q", "@{u}"], timeout)
    up = up.strip()
    rc_b, base, _ = git(root, ["merge-base", "HEAD", up], timeout) if up else (1, "", "")
    base = base.strip()
    if not up or rc_b != 0 or not base:
        return False, "no history shared with the upstream branch"
    rc, dirty, _ = git(root, ["status", "--porcelain", "--untracked-files=no"], timeout)
    if rc != 0 or dirty.strip():
        return False, "the clone has uncommitted changes"
    mine = changes(root, base, "HEAD", timeout)
    theirs = changes(root, base, up, timeout)
    if mine is None or theirs is None:
        return False, "git diff failed"
    if not mine:
        return False, "no local changes to carry"
    versions = path_versions(root, base, "HEAD", timeout)
    head = tree_entries(root, "HEAD", timeout)
    upstream = tree_entries(root, up, timeout)
    main_changed = set(p for _, p in theirs)
    main_changed -= own_copies(main_changed, versions, upstream)
    branch = branch_for(runtime, gitdir)
    outside = [p for _, p in mine if p in main_changed and not is_memory_path(p)]
    if outside:
        return False, "the upstream branch also changed %s" % ", ".join(sorted(outside))
    entries, removals, sides, merged = {}, [], [], []
    tmp = current().mkdtemp("agent-mirror-carry-")
    try:
        for st, p in mine:
            if p not in main_changed:
                if st == "D":
                    removals.append(p)
                else:
                    entries[p] = head[p]
                continue
            if st == "D" or p not in head:
                continue  # main changed what this clone deleted: main's version stays
            if os.path.basename(p) == "MEMORY.md":
                texts = [(show_bytes(root, rev, p) or b"").decode("utf-8", "replace") for rev in (base, up, "HEAD")]
                probe = os.path.join(tmp, "MEMORY.md")
                write_bytes(probe, union_merge(*texts).encode("utf-8"))
                rc, blob, _ = git(root, ["hash-object", "-w", "--no-filters", probe], timeout)
                if rc != 0 or not blob.strip():
                    return False, "git hash-object failed"
                entries[p] = (head[p][0], blob.strip())
                merged.append(p)
            else:
                side = side_path(p, branch).replace(os.sep, "/")
                entries[side] = head[p]
                sides.append((p, side))
        index = os.path.join(tmp, "index")
        env = {"GIT_INDEX_FILE": index}
        steps = [["read-tree", up]]
        if entries:
            add = ["update-index", "--add"]
            for p, (mode, blob) in sorted(entries.items()):
                add += ["--cacheinfo", "%s,%s,%s" % (mode, blob, p)]
            steps.append(add)
        if removals:
            steps.append(["update-index", "--force-remove", "--"] + removals)
        for step in steps:
            rc, _, stderr = run(["git", "-C", root] + step, timeout=timeout, extra_env=env)
            if rc != 0:
                return False, "git %s failed (%s)" % (step[0], short(stderr or "no output"))
        rc, tree, stderr = run(["git", "-C", root, "write-tree"], timeout=timeout, extra_env=env)
        if rc != 0 or not tree.strip():
            return False, "git write-tree failed (%s)" % short(stderr or "no output")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    rc, name, _ = git(root, ["rev-parse", "--abbrev-ref", "@{u}"], timeout)
    name = name.strip() or up[:12]
    rc, count, _ = git(root, ["rev-list", "--count", "%s..HEAD" % up], timeout)
    message = "memory: carry %s local commit(s) from %s onto %s" % (count.strip() or "the", runtime, name)
    argv = ident(root, timeout) + ["commit-tree", tree.strip(), "-p", up, "-m", message]
    rc, commit, stderr = git(root, argv, timeout)
    if rc != 0 or not commit.strip():
        return False, "git commit-tree failed (%s)" % short(stderr or "no output")
    rc, _, stderr = git(root, ["reset", "--quiet", "--keep", commit.strip()], timeout)
    if rc != 0:
        return False, "git reset --keep failed (%s)" % short(stderr or "no output")
    said = "carried this clone's changes onto %s in one commit (%d file(s))" % (name, len(mine))
    if merged:
        said += "; union-merged %s" % ", ".join(merged)
    for p, side in sides:
        warn("%s changed on both sides; kept %s's version and saved this clone's as %s" % (p, name, side))
    return True, said


# the developer side ---------------------------------------------------------------------------------


def fetch_inbox(root, remote, timeout):
    spec = "+refs/heads/%s*:refs/remotes/%s/%s*" % (PREFIX, remote, PREFIX)
    rc, _, stderr = git(root, ["fetch", "--quiet", "--prune", remote, spec], timeout)
    if rc != 0:
        warn("could not fetch inbox branches (%s)" % short(stderr or "no output"))
        return False
    return True


def inbox_branches(root, remote, timeout):
    rc, refs, _ = git(root, ["for-each-ref", "--format=%(refname)", "refs/remotes/%s/%s" % (remote, PREFIX)], timeout)
    if rc != 0:
        return []
    cut = len("refs/remotes/%s/" % remote)
    return sorted(r.strip()[cut:] for r in refs.splitlines() if r.strip())


def resolve_branch(name, remote):
    n = name.strip()
    for prefix in ("refs/remotes/%s/" % remote, "refs/heads/", "%s/" % remote):
        if n.startswith(prefix):
            n = n[len(prefix) :]
    return n if n.startswith(PREFIX) else PREFIX + n


def leaf(name):
    return name[len(PREFIX) :] if name.startswith(PREFIX) else name


def union_merge(base, ours, theirs):
    """A union merge for index files: keep ours, add theirs' new lines, never duplicate a line."""
    if theirs == base:
        return ours
    if ours == base:
        return theirs
    ours_lines = ours.splitlines()
    seen = set(ours_lines)
    base_lines = set(base.splitlines())
    extra = []
    for line in theirs.splitlines():
        if line.strip() and line not in seen and line not in base_lines:
            seen.add(line)
            extra.append(line)
    text = "\n".join(ours_lines + extra)
    return text + "\n" if text else ""


def side_path(path, branch):
    head, tail = os.path.split(path)
    stem, ext = os.path.splitext(tail)
    return os.path.join(head, "%s.from-%s%s" % (stem, leaf(branch), ext or ""))


class BranchReport:
    def __init__(self, name):
        self.name = name
        self.base = None
        self.memory = []  # [(status, path)]
        self.held = []  # [(status, path)]
        self.applied = []
        self.side_files = []  # [(path, side path)]
        self.kept_deletions = []
        self.blocked = []  # [(path, [pattern names])]
        self.cleared_sides = []  # side files the branch's newer version, now on main, replaced

    def handled(self):
        return self.base is not None and not self.held and not self.blocked and not self.kept_deletions


def changes(root, base, ref, timeout):
    rc, text, _ = git(root, ["diff", "--name-status", "--no-renames", "-z", base, ref], timeout)
    if rc != 0:
        return None
    tokens = [t for t in text.split("\0")]
    found = []
    i = 0
    while i + 1 < len(tokens):
        status, path = tokens[i].strip(), tokens[i + 1]
        i += 2
        if status and path:
            found.append((status[0], path))
    return found


def is_memory_path(path):
    """True only for a plain path under memory/: what sync may apply from an inbox branch on its own.

    Everything else is held for review, in particular projects/*/env.json, projects/*/cloud/** and
    store.json, which cloud setup runs as root. A part that is empty, '.', '..', or holds a backslash, a
    colon or a NUL is held too, so no spelling of a path can leave memory/ on any platform.
    """
    parts = str(path).split("/")
    if len(parts) < 2 or parts[0] != "memory":
        return False
    for part in parts:
        if part in ("", ".", "..") or any(c in part for c in ("\\", ":", "\0")):
            return False
    return True


def analyse(root, remote, name, timeout):
    """BranchReport with the branch's changes split into memory and held, nothing applied."""
    rep = BranchReport(name)
    ref = "refs/remotes/%s/%s" % (remote, name)
    rc, base, _ = git(root, ["merge-base", "HEAD", ref], timeout)
    if rc != 0 or not base.strip():
        return rep
    rep.base = base.strip()
    found = changes(root, rep.base, ref, timeout) or []
    rep.memory = [(st, p) for st, p in found if is_memory_path(p)]
    rep.held = [(st, p) for st, p in found if not is_memory_path(p)]
    return rep


def inside_memory(root, dest):
    """True when dest, with every link in its folders resolved, stays inside <root>/memory.

    The memory folder itself must not be a link either: the base is <real root>/memory, not where a
    link named memory points.
    """
    base = os.path.normcase(os.path.join(os.path.realpath(root), "memory"))
    real = os.path.normcase(os.path.realpath(os.path.dirname(dest)))
    return real == base or real.startswith(base.rstrip(os.sep) + os.sep)


def apply_memory(root, remote, rep, timeout, dry_run):
    """Apply a branch's memory changes to the working tree (and commit them unless dry_run)."""
    from agent_mirror.sync import SECRET_PATTERNS

    if rep.base is None:
        return []
    ref = "refs/remotes/%s/%s" % (remote, rep.name)
    rc, changed, _ = git(root, ["diff", "--name-only", "-z", rep.base, "HEAD"], timeout)
    main_changed = set(p for p in changed.split("\0") if p) if rc == 0 else set()
    # main holding a version the branch itself wrote is an earlier apply of this branch, not a change of main's
    versions = path_versions(root, rep.base, ref, timeout)
    head = tree_entries(root, "HEAD", timeout)
    main_changed -= own_copies(main_changed, versions, head)
    contents = {}
    for st, p in rep.memory:
        if st == "D":
            continue
        data = show_bytes(root, ref, p) or b""
        contents[p] = data
        text = data.decode("utf-8", "replace")
        hits = [n for n, rx in SECRET_PATTERNS if rx.search(text)]
        if hits:
            rep.blocked.append((p, hits))
    if rep.blocked:
        return []
    for st, p in rep.memory:
        dest = os.path.join(root, *p.split("/"))
        if not inside_memory(root, dest) or os.path.islink(dest):
            rep.blocked.append((p, ["path-outside-memory"]))
    if rep.blocked:
        return []
    touched = []
    # side files this branch left earlier that hold one of its own versions (a later version replaces them)
    stale_sides = {}
    for st, p in rep.memory:
        side = side_path(p, rep.name).replace(os.sep, "/")
        if st != "D" and side in head and head[side][1] in versions.get(p, ()):
            stale_sides[p] = side
    for st, p in rep.memory:
        dest = os.path.join(root, *p.split("/"))
        ours = read_bytes(dest)
        if st == "D":
            if p in main_changed:
                rep.kept_deletions.append(p)
            elif ours is not None:
                rep.applied.append(p)
                touched.append(p)
                if not dry_run:
                    os.remove(dest)
            continue
        theirs = contents[p]
        if ours == theirs or p not in main_changed:
            # the branch's version is on main now: a side file this branch left for p earlier is superseded
            side = stale_sides.get(p)
            if side:
                rep.cleared_sides.append(side)
                touched.append(side)
                if not dry_run:
                    os.remove(os.path.join(root, *side.split("/")))
        if ours == theirs:
            continue
        if p not in main_changed:
            result = theirs
        elif os.path.basename(p) == "MEMORY.md":
            base = (show_bytes(root, rep.base, p) or b"").decode("utf-8", "replace")
            merged = union_merge(base, (ours or b"").decode("utf-8", "replace"), theirs.decode("utf-8", "replace"))
            result = merged.encode("utf-8")
            if result == ours:
                continue
        else:
            side = side_path(p, rep.name)
            side_dest = os.path.join(root, *side.split("/"))
            if read_bytes(side_dest) != theirs:
                rep.side_files.append((p, side))
                touched.append(side)
                if not dry_run:
                    write_bytes(side_dest, theirs)
            continue
        rep.applied.append(p)
        touched.append(p)
        if not dry_run:
            write_bytes(dest, result)
    if touched and not dry_run:
        commit_paths(root, touched, "memory: apply %s (%d file(s))" % (rep.name, len(touched)), timeout)
    return touched


def report(rep):
    if rep.base is None:
        warn(
            "%s shares no history with the main branch; left alone (agent-mirror review discard %s)"
            % (rep.name, rep.name)
        )
        return
    if rep.blocked:
        outside = [p for p, h in rep.blocked if "path-outside-memory" in h]
        if outside:
            warn(
                "%s: a memory path resolves outside memory/ (a link); nothing applied (%s); see "
                "`agent-mirror review show %s`" % (rep.name, ", ".join(outside), rep.name)
            )
        else:
            warn(
                "%s: the secret scan blocked it; nothing applied (%s)"
                % (rep.name, "; ".join("%s: %s" % (p, ", ".join(h)) for p, h in rep.blocked))
            )
    if rep.applied:
        out("%s: applied %d memory file(s): %s" % (rep.name, len(rep.applied), ", ".join(rep.applied)))
    if rep.cleared_sides:
        out(
            "%s: removed %d side file(s) the branch's version on main replaces: %s"
            % (rep.name, len(rep.cleared_sides), ", ".join(rep.cleared_sides))
        )
    for p, side in rep.side_files:
        warn(
            "%s: %s changed on both sides; kept main's version and saved the branch's as %s (not in the index)"
            % (rep.name, p, side)
        )
    for p in rep.kept_deletions:
        warn("%s: the branch deletes %s, but main changed it; kept" % (rep.name, p))
    if rep.held:
        warn(
            "%s: held for review (not applied): %s; see `agent-mirror review show %s`"
            % (rep.name, ", ".join(p for _, p in rep.held), rep.name)
        )


def delete_branch(root, remote, name, timeout):
    rc, _, stderr = git(root, ["push", "--quiet", remote, "--delete", "refs/heads/%s" % name], timeout)
    git(root, ["update-ref", "-d", "refs/remotes/%s/%s" % (remote, name)], timeout)
    if rc != 0:
        warn("could not delete %s on %s (%s)" % (name, remote, short(stderr or "no output")))
        return False
    return True


def process_inbox(root, remote, timeout):
    """Apply every inbox branch's memory changes. Returns the branches that can be deleted after the push."""
    if not fetch_inbox(root, remote, timeout):
        return []
    done = []
    for name in inbox_branches(root, remote, timeout):
        rep = analyse(root, remote, name, timeout)
        apply_memory(root, remote, rep, timeout, dry_run=False)
        report(rep)
        if rep.handled():
            done.append(name)
    return done


def held_summary(root, remote, timeout):
    """[(branch, held paths)] from the remote-tracking refs as of the last fetch (no network)."""
    found = []
    for name in inbox_branches(root, remote, timeout):
        rep = analyse(root, remote, name, timeout)
        found.append((name, [p for _, p in rep.held], len(rep.memory)))
    return found


# agent-mirror review ----------------------------------------------------------------------------------


def cmd_review(args, ctx):
    runtime = detect_runtime()
    if runtime in CLOUD_RUNTIMES:
        err("agent-mirror review runs on a developer machine (this is %s)" % runtime)
        return 2
    store = ctx.require_store()
    root, timeout = store.root, args.timeout
    remote, main = upstream_parts(root, timeout)
    if not remote:
        err("the store has no upstream branch, so there are no inbox branches to review")
        return 1
    fetch_inbox(root, remote, timeout)
    action = args.action or "list"
    if action == "list":
        names = inbox_branches(root, remote, timeout)
        if not names:
            out("no inbox branches on %s" % remote)
            return 0
        for name in names:
            rep = analyse(root, remote, name, timeout)
            held = ", ".join(p for _, p in rep.held) or "none"
            out("%s: %d memory change(s), held for review: %s" % (name, len(rep.memory), held))
        return 0
    if not args.branch:
        err("review %s needs a BRANCH (agent-mirror review list shows them)" % action)
        return 2
    name = resolve_branch(args.branch, remote)
    if name not in inbox_branches(root, remote, timeout):
        err("no inbox branch %s on %s" % (name, remote))
        return 1
    rep = analyse(root, remote, name, timeout)
    ref = "refs/remotes/%s/%s" % (remote, name)
    if action == "discard":
        if delete_branch(root, remote, name, timeout):
            out("discarded %s (deleted on %s); nothing from it was applied by this command" % (name, remote))
            return 0
        return 1
    if rep.base is None:
        err("%s shares no history with the main branch; discard it instead" % name)
        return 1
    if action == "show":
        out("%s (from %s)" % (name, rep.base[:12]))
        for st, p in rep.memory:
            out("  memory %s %s (applied by sync)" % (st, p))
        for st, p in rep.held:
            out("  held   %s %s" % (st, p))
        if rep.held:
            rc, diff, _ = git(root, ["diff", rep.base, ref, "--"] + [p for _, p in rep.held], timeout)
            out(diff.rstrip())
        return 0
    # accept
    rc, dirty, _ = git(root, ["status", "--porcelain", "--", "memory"] + [p for _, p in rep.held], timeout)
    if dirty.strip():
        err(
            "uncommitted local changes touch these paths; run `agent-mirror sync` or commit first:\n%s" % dirty.rstrip()
        )
        return 1
    held_paths = [p for _, p in rep.held]
    chosen = list(args.paths) if args.paths else list(held_paths)
    unknown = [p for p in chosen if p not in held_paths]
    if unknown:
        err("not held on %s: %s" % (name, ", ".join(unknown)))
        return 2
    apply_memory(root, remote, rep, timeout, dry_run=False)
    report(rep)
    if rep.blocked:
        return 3
    from agent_mirror.sync import scan_file

    rc, stat, _ = git(root, ["diff", "--stat", rep.base, ref, "--"] + chosen, timeout) if chosen else (0, "", "")
    if chosen:
        out("accepting from %s:\n%s" % (name, stat.rstrip()))
    rc, changed, _ = git(root, ["diff", "--name-only", "-z", rep.base, "HEAD"], timeout)
    main_changed = set(p for p in changed.split("\0") if p)
    status = dict((p, st) for st, p in rep.held)
    tmp = current().mkdtemp("agent-mirror-review-")
    try:
        for p in chosen:
            if status[p] == "D":
                continue
            data = show_bytes(root, ref, p) or b""
            probe = os.path.join(tmp, "f")
            write_bytes(probe, data)
            hits = scan_file(probe)
            if hits:
                err("the secret scan blocked %s (%s); nothing accepted" % (p, ", ".join(hits)))
                return 3
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for p in chosen:
        dest = os.path.join(root, *p.split("/"))
        if p in main_changed:
            warn("main also changed %s since the branch started; the branch version replaces it" % p)
        if status[p] == "D":
            if os.path.lexists(dest):
                os.remove(dest)
        else:
            write_bytes(dest, show_bytes(root, ref, p) or b"")
    if chosen:
        commit_paths(root, chosen, "review: accept %d file(s) from %s" % (len(chosen), name), timeout)
    rc, ahead, _ = git(root, ["rev-list", "--count", "@{u}..HEAD"], timeout)
    if rc == 0 and ahead.strip() not in ("", "0"):
        rc, _, stderr = git(root, ["push", "--quiet"], timeout)
        if rc != 0:
            warn(
                "push failed (%s); the accepted commit stays local and %s is kept"
                % (short(stderr or "no output"), name)
            )
            return 1
        out("pushed %s commit(s) to %s/%s" % (ahead.strip(), remote, main))
    if set(chosen) == set(held_paths) and not rep.kept_deletions:
        if delete_branch(root, remote, name, timeout):
            out("accepted and deleted %s" % name)
    else:
        out("accepted %d file(s); %s is kept for the rest" % (len(chosen), name))
    return 0
