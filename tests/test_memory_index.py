"""0.5.11: the memory index on cloud machines.

A real cloud session had no memory index in its context: Claude Code was started on the vendor's cached machine
before the session's hook made the memory link. Now `cloud bootstrap` makes the links during setup, a cloud
`session-start` prints each project's index in a delimited block that fits the hook's output budget, and doctor,
sync and the block warn when an index is over Claude Code's loader limits.
"""

import io
import json
import os
import re
import tempfile
import unittest

from helpers import setUpModule  # noqa: F401 (the sandbox guard runs first)
from helpers import SHARED_BODY, ToolTest, memory_dir, read, remove_tree, write

from agent_mirror import memory_index as mi
from agent_mirror.bootstrap import setup_links_summary
from agent_mirror.links import remove_link
from agent_mirror.platforms import claude_slug
from agent_mirror.projects import repo_basename
from agent_mirror.session import CountingStdout

CLOUD = {"AGENT_RUNTIME": "claude-cloud"}
SECRETISH_BODY = "a body line that must never be printed"


def index_text(n, words=30, start=0):
    """n neutral index lines; line i has a summary of `words` + i % 7 words."""
    return "".join(
        "- [Topic %d](topic_%d.md): " % (i, i) + " ".join("word%d" % w for w in range(words + i % 7)) + "\n"
        for i in range(start, start + n)
    )


def real_shaped_index():
    """87 neutral lines shaped like a real index: about 195 characters on average, titles of 20 to 60 characters,
    file names of 20 to 50 (deterministic)."""
    title_lengths = (20, 24, 28, 31, 34, 37, 40, 45, 52, 60)
    file_lengths = (20, 23, 26, 28, 30, 32, 35, 40, 45, 50)
    lines = []
    for i in range(87):
        title = ("Topic %02d " % i + "about-the-subject-" * 4)[: title_lengths[i % 10] - 1] + "."
        stem = ("note_%02d_" % i + "subject_area_" * 5)[: file_lengths[(i * 3) % 10] - 3]
        head = "- [%s](%s.md): " % (title, stem)
        words = " ".join("w%02d" % w for w in range(60))
        lines.append(head + words[: max(20, 195 + (i % 9) * 6 - 24 - len(head))].rstrip())
    return "\n".join(lines) + "\n"


def last_record(home):
    with open(os.path.join(home, ".cache", "agent-mirror", "session-start.jsonl"), encoding="utf-8") as fh:
        lines = [ln for ln in fh.read().splitlines() if ln.strip()]
    return json.loads(lines[-1])


def step(home, name):
    return dict((s["name"], s) for s in last_record(home)["steps"]).get(name)


def blocks(text):
    """{project: [lines]} of every printed block, delimiters included."""
    found, current, name = {}, None, None
    for line in text.splitlines():
        m = re.match(r"^=== BEGIN agent-mirror memory index: project (\S+), ", line)
        if m:
            name, current = m.group(1), [line]
            continue
        if current is not None:
            current.append(line)
            if line.startswith("=== END agent-mirror memory index: "):
                found[name] = current
                current = None
    return found


class BlockTest(unittest.TestCase):
    """render_block on its own: format, budget, counts, delimiters (in-process, files in a temp folder)."""

    def setUp(self):
        self.base = os.path.realpath(tempfile.mkdtemp(prefix="agent-mirror-index-"))
        self.addCleanup(remove_tree, self.base)
        self.path = os.path.join(self.base, "memory", "demo", "MEMORY.md")

    def index(self, text):
        write(self.path, text)
        return self.path

    def test_a_small_index_is_printed_whole(self):
        self.index("- [Alpha](alpha.md): first fact\n\n- [Beta](beta.md): second fact\n")
        lines, stats = mi.render_block("demo", self.path, 9000)
        folder = os.path.dirname(self.path)
        self.assertRegex(
            lines[0],
            r"^=== BEGIN agent-mirror memory index: project demo, 2 lines, %s\. The memory files it names are in "
            r"%s; read one when it is relevant \[[0-9a-f]{8}\] ===$"
            % (re.escape(self.path), re.escape(folder + os.sep)),
        )
        self.assertEqual(lines[1:3], ["  - [Alpha](alpha.md): first fact", "  - [Beta](beta.md): second fact"])
        token = lines[0].rsplit("[", 1)[1].split("]")[0]
        self.assertEqual(lines[3], "=== END agent-mirror memory index: project demo [%s] ===" % token)
        self.assertEqual(len(lines), 4)
        self.assertEqual((stats["shortened"], stats["titled"], stats["hidden"], stats["lines"]), (0, 0, 0, 2))
        self.assertEqual(stats["chars"], sum(len(x) + 1 for x in lines))
        print("\n%s: the block for a small index:\n%s" % (self.id(), "\n".join(lines)))

    def test_an_index_over_the_budget_is_shortened_deterministically_and_nothing_is_dropped_silently(self):
        self.index(index_text(90, words=40))
        lines, stats = mi.render_block("demo", self.path, 5000)
        again, _ = mi.render_block("demo", self.path, 5000)
        self.assertEqual(lines, again)
        self.assertLessEqual(stats["chars"], 5000)
        text = "\n".join(lines)
        for i in range(90):  # every memory keeps its complete title and file name
            self.assertIn("  - [Topic %d](topic_%d.md)" % (i, i), text)
        self.assertEqual((stats["hidden"], stats["by_file"]), (0, 0))
        self.assertGreater(stats["summaries_cut"], 0)
        note = [x for x in lines if x.startswith("agent-mirror: This copy is shortened")]
        self.assertEqual(len(note), 1, lines)
        self.assertIn("%d of 90 summaries cut at a word, marked [...]" % stats["summaries_cut"], note[0])
        self.assertTrue(note[0].endswith(". Before starting work, read the full index: %s" % self.path), note[0])
        self.assertEqual(lines[-2], note[0])  # the last line before the end line
        for x in lines[1:-1]:
            if x.startswith("  "):
                self.assertLessEqual(len(x) - 2, mi.LINE_MAX)
        print(
            "\n%s: the shortened form (first and last lines):\n%s\n...\n%s"
            % (self.id(), "\n".join(lines[:4]), "\n".join(lines[-4:]))
        )

    def test_summaries_share_the_room_by_need(self):
        """Every line first gets its title and file name; the rest is water-filled: short summaries stay whole,
        long ones are cut to about one common length."""
        short_lines = ["- [Short %d](short_%d.md): a brief note" % (i, i) for i in range(10)]
        long_lines = [
            "- [Long %d](long_%d.md): " % (i, i) + " ".join("detail%d" % w for w in range(30 + i)) for i in range(10)
        ]
        self.index("\n".join(short_lines + long_lines) + "\n")
        lines, stats = mi.render_block("demo", self.path, 2600)
        body = [x[2:] for x in lines if x.startswith("  ")]
        self.assertEqual(body[:10], short_lines)  # short summaries stay whole
        cut = body[10:]
        self.assertTrue(all(x.endswith(" [...]") for x in cut), cut)
        for i, x in enumerate(cut):
            self.assertTrue(x.startswith("- [Long %d](long_%d.md): detail0" % (i, i)), x)
        lengths = [len(x) - len(mi.parts(x)[0]) for x in cut]  # the summary part of each cut line
        self.assertLessEqual(max(lengths) - min(lengths), 12, lengths)  # cut evenly (word boundaries aside)
        self.assertEqual((stats["summaries_cut"], stats["titled"], stats["by_file"]), (10, 0, 0))
        # with room for nothing but the titles and file names, every summary goes and every link stays
        least = mi.block_need("demo", self.path, key="least")
        lines, stats = mi.render_block("demo", self.path, least)
        self.assertLessEqual(stats["chars"], least)
        body = [x[2:] for x in lines if x.startswith("  ")]
        self.assertEqual(body[10:], ["- [Long %d](long_%d.md)" % (i, i) for i in range(10)])
        self.assertEqual(stats["by_file"], 0)

    def test_a_tiny_budget_keeps_file_names_then_counts_what_is_left_out(self):
        self.index(index_text(40, words=20))
        least = mi.block_need("demo", self.path, key="least")
        lines, stats = mi.render_block("demo", self.path, least - 400)
        body = [x[2:] for x in lines if x.startswith("  ")]
        self.assertEqual(len(body), 40)
        self.assertGreater(stats["by_file"], 0)
        k = 40 - stats["by_file"]
        self.assertEqual(body[:k], ["- [Topic %d](topic_%d.md)" % (i, i) for i in range(k)])
        self.assertEqual(body[k:], ["- topic_%d.md" % i for i in range(k, 40)])  # the title goes, the file stays
        note = [x for x in lines if x.startswith("agent-mirror: This copy is shortened")][0]
        self.assertIn("%d lines showing only the file name" % stats["by_file"], note)
        lines, stats = mi.render_block("demo", self.path, 900)  # not even every file name fits
        body = [x[2:] for x in lines if x.startswith("  ")]
        self.assertGreater(stats["hidden"], 0)
        self.assertEqual(body, ["- topic_%d.md" % i for i in range(len(body))])
        note = [x for x in lines if x.startswith("agent-mirror: This copy is shortened")][0]
        self.assertIn("the last %d lines not listed" % stats["hidden"], note)
        self.assertLessEqual(stats["chars"], 900)

    def test_the_instruction_line_comes_exactly_when_something_was_shortened(self):
        self.index(index_text(5, words=5))
        lines, stats = mi.render_block("demo", self.path, 9000)
        self.assertFalse([x for x in lines if "This copy is shortened" in x], lines)
        self.assertEqual(stats["shortened"] + stats["by_file"] + stats["hidden"], 0)
        need = mi.block_need("demo", self.path)
        self.assertEqual(stats["chars"], need)
        lines, stats = mi.render_block("demo", self.path, need - 40)
        self.assertEqual(len([x for x in lines if "This copy is shortened" in x]), 1, lines)
        self.index("- [Over](over.md): " + "word " * 80 + "\n")  # over LINE_MAX: cut even with room to spare
        lines, stats = mi.render_block("demo", self.path, 9000)
        self.assertEqual(len([x for x in lines if "This copy is shortened" in x]), 1, lines)
        self.assertTrue(lines[1].startswith("  - [Over](over.md): word"), lines)

    def test_odd_lines_never_crash_and_keep_the_first_link(self):
        odd = [
            "# Memory index",
            "- [Unbalanced(unbalanced.md): " + "text " * 40,
            "- [No summary](no_summary.md)",
            "- [First](first.md) and [Second](second.md): " + "words " * 40,
            "- [](empty_title.md): " + "more " * 40,
            "- [Nested [inner]](nested.md): " + "deep " * 40,
            "Free text that runs on " + "and on " * 40,
            "* [Star bullet](star.md) - " + "dash " * 40,
            "- [Spaced](my file.md): " + "space " * 40,
        ]
        self.index("\n".join(odd) + "\n")
        for budget in (9000, 1500, 700, 300, 0):
            lines, stats = mi.render_block("demo", self.path, budget)
            self.assertIsNotNone(lines)
            if len(lines) > 2:
                self.assertLessEqual(stats["chars"], max(budget, 0) or stats["chars"])
        lines, _ = mi.render_block("demo", self.path, 1500)
        body = [x[2:] for x in lines if x.startswith("  ")]
        self.assertIn("# Memory index", body)
        self.assertIn("- [No summary](no_summary.md)", body)
        self.assertTrue(any(x.startswith("- [First](first.md)") for x in body), body)
        self.assertTrue(any(x.startswith("- [](empty_title.md)") for x in body), body)
        self.assertTrue(any(x.startswith("* [Star bullet](star.md)") for x in body), body)
        for x in body:
            self.assertLessEqual(len(x), mi.LINE_MAX)
        self.assertEqual(mi.parts("- [First](first.md) and [Second](second.md): x")[0], "- [First](first.md)")
        self.assertIsNone(mi.parts("- [Unbalanced(unbalanced.md): x"))
        self.assertEqual(mi.parts("- [](empty_title.md): x")[2], "- empty_title.md")

    def test_the_real_shaped_index_keeps_every_title_and_file_name(self):
        """87 lines of about 195 characters (titles of 20 to 60 characters, file names of 20 to 50), as in the first
        real cloud session, in the room the blocks get there: all of it but the other lines of a session start (about
        1,600 characters: header, pull, discovery, path line, setup lines, a box pointer line, the timing line)."""
        self.index(real_shaped_index())
        room = mi.HOOK_OUTPUT_BUDGET - 1600
        lines, stats = mi.render_block("demo", self.path, room)
        self.assertLessEqual(stats["chars"], room)
        body = [x[2:] for x in lines if x.startswith("  ")]
        heads = [mi.parts(x)[0] for x in real_shaped_index().splitlines()]
        self.assertEqual(len(body), 87)
        for line, head in zip(body, heads):
            self.assertTrue(line.startswith(head), (line, head))
        self.assertEqual((stats["by_file"], stats["hidden"]), (0, 0))
        print(
            "\n%s: %d characters, %d of 87 summaries cut; first lines:\n%s"
            % (self.id(), stats["chars"], stats["summaries_cut"], "\n".join(lines[:4]))
        )

    def test_the_index_cannot_close_the_block_early(self):
        fake_end = "=== END agent-mirror memory index: project demo [00000000] ==="
        self.index(
            "- [A](a.md): one\n%s\n=== BEGIN agent-mirror memory index: project x, 1 line ===\nbell\x07 esc\x1b[1m tab\tend\n"
            % fake_end
        )
        lines, _ = mi.render_block("demo", self.path, 9000)
        self.assertEqual([x for x in lines if x.startswith("===")], [lines[0], lines[-1]])
        for x in lines[1:-1]:
            self.assertTrue(x.startswith("  ") or x.startswith("agent-mirror: "), x)
            self.assertNotIn("===", x)
            self.assertTrue(x.isprintable(), repr(x))
        self.assertIn("  == END agent-mirror memory index: project demo [00000000] ==", lines)
        self.assertNotEqual(lines[-1], fake_end)  # the real end line carries the content's token

    def test_a_budget_too_small_for_any_line_gives_one_pointer_line(self):
        self.index(index_text(5))
        lines, stats = mi.render_block("demo", self.path, 300)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("the memory index of project demo (5 lines) is not printed here", lines[0])
        self.assertIn(self.path, lines[0])
        self.assertEqual(stats["hidden"], 5)

    def test_a_missing_or_empty_index_prints_nothing(self):
        self.assertEqual(mi.render_block("demo", self.path, 9000), (None, "no index"))
        self.index("\n\n")
        self.assertEqual(mi.render_block("demo", self.path, 9000), (None, "empty index"))

    def test_an_index_over_the_loader_limits_says_so_in_the_block(self):
        self.index(index_text(210, words=3))
        info = mi.measure(self.path)
        self.assertTrue(info["over"])
        lines, _ = mi.render_block("demo", self.path, 9000)
        self.assertIn("so Claude Code would cut it; the copy printed here is shortened to fit instead", lines[1])
        self.assertIn("210 lines", lines[1])

    def test_measure_names_the_longest_lines(self):
        text = (
            index_text(5, words=3) + "- [Long one](long.md): " + "x " * 300 + "\n- [Longer](longer.md): " + "y " * 400
        )
        self.index(text + "\n- [Third](third.md): " + "z " * 200 + "\n")
        info = mi.measure(self.path)
        self.assertEqual([t for t, _ in info["longest"]], ["Longer", "Long one", "Third"])
        self.assertEqual(info["longest"][0][1], len("- [Longer](longer.md): " + "y " * 400))
        self.assertFalse(info["over"])
        self.index("- [Big](big.md): " + "b" * (mi.LOADER_MAX_BYTES + 1) + "\n")
        self.assertTrue(mi.measure(self.path)["over"])

    def test_shortening_and_allocation(self):
        self.assertEqual(mi.shorten("short", 10), "short")
        cut = mi.shorten("alpha beta gamma delta epsilon", 20)
        self.assertEqual(cut, "alpha beta [...]")
        self.assertLessEqual(len(cut), 20)
        self.assertEqual(mi.allocate([100, 5000, 300], 3000), [100, 2600, 300])
        self.assertEqual(mi.allocate([4000, 4000], 3000), [1500, 1500])

    def test_repo_basename(self):
        for repo, name in (
            ("Example/demo", "demo"),
            ("https://github.com/example-org/my.repo.git", "my.repo"),
            ("git@github.com:example-org/Other.git/", "Other"),
            ("", None),
            (None, None),
            ("example-org/..", None),
        ):
            self.assertEqual(repo_basename(repo), name, repo)


class OutputPriorityTest(unittest.TestCase):
    """session.CountingStdout: past a limit it summarises routine lines and keeps every other line, up to a ceiling."""

    def counter(self, start=0):
        stream = io.StringIO()
        return stream, CountingStdout(stream, start)

    def say(self, counter, text):
        """What print(text) writes: the text, then the newline on its own."""
        counter.write(text)
        counter.write("\n")

    def test_routine_lines_are_summarised_and_notices_are_kept_wherever_they_are(self):
        stream, c = self.counter()
        c.limit(1500, 6000)
        self.say(c, "agent-mirror 0.5.11 session-start: runtime claude-cloud, store /store")
        for i in range(60):
            self.say(c, "linked ~/.claude/skills/skill-%02d -> /store/skills/skill-%02d" % (i, i))
            if i == 30:
                self.say(c, "warning: something in the middle went wrong\n  with a second line of detail")
        self.say(c, "left alone: skill:alpha (reconcile): a cloud machine leaves it as it is")
        self.say(c, "companion tools: something is already at ../tools; left alone")
        c.release()
        text = stream.getvalue()
        self.assertIn("\nwarning: something in the middle went wrong\n  with a second line of detail\n", text)
        self.assertIn("\nleft alone: skill:alpha (reconcile)", text)
        self.assertIn("\ncompanion tools: something is already at ../tools; left alone\n", text)
        shown = [x for x in text.splitlines() if x.startswith("linked ")]
        self.assertLess(len(shown), 60)
        self.assertIn(
            "agent-mirror: left out here to keep this hook's output within Claude Code's limit: %d routine lines "
            "(%d linked)" % (60 - len(shown), 60 - len(shown)),
            text,
        )
        self.assertEqual(c.count, len(text))
        self.assertLessEqual(len(text) - len(text.splitlines()[-1]) - 1, 1500 + 400)  # notices after the limit
        self.assertFalse(any(x == "" for x in text.splitlines()), "a held line left an empty line behind")

    def test_the_ceiling_holds_everything_and_counts_the_warnings(self):
        stream, c = self.counter(start=100)
        c.limit(200, 1000)
        for i in range(40):
            self.say(c, "warning: problem number %02d with a fairly long description of what went wrong" % i)
        c.release()
        text = stream.getvalue()
        self.assertLessEqual(c.count - 100 - len(text.splitlines()[-1]) - 1, 900)
        last = text.splitlines()[-1]
        self.assertRegex(last, r"\d+ other lines past the limit, \d+ of them warnings")
        held = int(re.search(r"(\d+) other lines", last).group(1))
        self.assertEqual(held + len(text.splitlines()) - 1, 40)
        self.assertLessEqual(len(last), 249)

    def test_nothing_is_held_without_a_limit_and_release_says_nothing_then(self):
        stream, c = self.counter()
        for i in range(100):
            self.say(c, "linked ~/.claude/skills/s%d -> /store/skills/s%d" % (i, i))
        c.release()
        self.assertEqual(len(stream.getvalue().splitlines()), 100)


class CloudSessionIndexTest(ToolTest):
    """What a cloud session start prints: the block after the other lines, within the output budget."""

    def start(self, *extra, **env):
        full = dict(CLOUD)
        full.update(env)
        return self.run_tool("session-start", "--project", "demo", "--project-path", self.project, *extra, env=full)

    def test_a_cloud_session_start_prints_the_index_and_records_the_step(self):
        write(self.s("memory", "demo", "shared.md"), SHARED_BODY + SECRETISH_BODY + "\n")
        rc, out = self.start()
        self.assertEqual(rc, 0, out)
        found = blocks(out)
        self.assertEqual(sorted(found), ["demo"], out)
        self.assertEqual(found["demo"][1], "  - [Shared](shared.md): shared memory")
        index_line = "memory index: " + self.s("memory", "demo", "MEMORY.md")
        self.assertLess(out.index(index_line), out.index("=== BEGIN"))
        self.assertLess(out.index("=== END"), out.index("\ntiming: "))
        self.assertNotIn(SECRETISH_BODY, out)  # only the index, never a memory file's body
        self.assertIn("\nlinked ~/.claude/skills/beta -> ", out)  # with room to spare, routine lines are printed
        self.assertNotIn("left out here", out)
        rec = step(self.home, "memory index (demo)")
        self.assertEqual(rec["status"], "ok")
        self.assertEqual(rec["printed_bytes"], len("\n".join(found["demo"]).encode("utf-8")) + 1)
        self.assertEqual(
            [
                rec[k]
                for k in ("lines_shortened", "summaries_cut", "lines_by_title", "lines_by_file_name", "lines_not_shown")
            ],
            [0, 0, 0, 0, 0],
        )
        rc, probe = self.run_tool("probe", env=CLOUD)
        self.assertRegex(
            probe,
            r"memory index \(demo\) +[0-9.]+ s  ok \(lines_by_file_name 0, lines_by_title 0, .*printed_bytes \d+, summaries_cut 0\)",
        )

    def test_the_switches_turn_it_off(self):
        rc, out = self.start("--no-memory-index")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("=== BEGIN", out)
        self.assertIn("memory index: " + self.s("memory", "demo", "MEMORY.md"), out)  # the path line stays
        self.assertEqual(step(self.home, "memory index (demo)")["status"], "skipped (--no-memory-index)")
        meta = json.loads(read(self.s("store.json")))
        meta["cloud"] = {"print_memory_index": False}
        write(self.s("store.json"), json.dumps(meta))
        rc, out = self.start()
        self.assertNotIn("=== BEGIN", out)
        self.assertEqual(
            step(self.home, "memory index (demo)")["status"], "skipped (store.json cloud.print_memory_index is false)"
        )
        meta["cloud"] = {"print_memory_index": True}
        write(self.s("store.json"), json.dumps(meta))
        rc, out = self.start()
        self.assertIn("=== BEGIN", out)

    def test_a_developer_machine_prints_nothing_new(self):
        write(self.s("memory", "demo", "MEMORY.md"), index_text(300, words=40))
        rc, out = self.start(CLAUDECODE="1", AGENT_RUNTIME=None)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("=== BEGIN", out)
        self.assertNotIn("timing:", out)
        self.assertEqual([s["name"] for s in last_record(self.home)["steps"]], ["store pull", "box push check (demo)"])

    def test_a_missing_index(self):
        os.remove(self.s("memory", "demo", "MEMORY.md"))
        rc, out = self.start()
        self.assertEqual(rc, 0, out)
        self.assertIn("memory index: none yet for demo", out)
        self.assertNotIn("=== BEGIN", out)
        self.assertEqual(step(self.home, "memory index (demo)")["status"], "skipped (no index)")

    def test_several_projects_each_get_a_block(self):
        session = os.path.join(self.base, "session")
        for name, origin in (
            ("demo-clone", "https://github.com/Example/demo.git"),
            ("other", "git@github.com:example-org/other.git"),
        ):
            path = os.path.join(session, name)
            os.makedirs(path)
            self.git("init", "-q", cwd=path)
            self.git("remote", "add", "origin", origin, cwd=path)
        write(self.s("projects", "other", "env.json"), json.dumps({"repo": "example-org/other"}))
        write(self.s("memory", "other", "MEMORY.md"), index_text(70, words=40))
        write(self.s("memory", "demo", "MEMORY.md"), index_text(70, words=40))
        rc, out = self.run_tool("session-start", env=dict(CLOUD, CLAUDE_PROJECT_DIR=session))
        self.assertEqual(rc, 0, out)
        found = blocks(out)
        self.assertEqual(sorted(found), ["demo", "other"], out)
        self.assertNotEqual(found["demo"][0][-14:], found["other"][0][-14:])  # each has its own token
        for name in ("demo", "other"):
            text = "\n".join(found[name])
            for i in range(70):
                self.assertIn("[Topic %d](topic_%d.md)" % (i, i), text)
        self.assertLessEqual(len(out), mi.HOOK_OUTPUT_BUDGET)

    def test_the_whole_output_fits_the_budget_with_a_full_box_listing(self):
        """A large index (over the loader limits), a box index with long session and folder notes: every
        session-start line together stays within the budget, the block is whole and comes first."""
        write(self.s("memory", "demo", "MEMORY.md"), index_text(110, words=45))
        sessions = [
            {
                "id": "2026-11-%02dT10-00-00Z-cloud-%d" % (d, d),
                "label": "run-%d" % d,
                "files": 3,
                "note": "n " * 240,
                "updated": "2026-11-%02dT10:00:00Z" % d,
            }
            for d in range(1, 9)
        ]
        owners = dict(
            ("folder-%02d" % i, {"machine_id": "f" * 32, "machine_name": "desk", "note": "o " * 240}) for i in range(30)
        )
        write(
            self.s("projects", "demo", "box_index.jsonl"),
            json.dumps({"sessions": sessions, "more": 4}) + "\n" + json.dumps({"owners": owners}) + "\n",
        )
        # a transfer program is never started from outside the sandbox: the listing comes from the committed index
        rc, out = self.start()
        self.assertEqual(rc, 0, out)
        self.assertIn("from the committed index", out)
        print(
            "\n%s: %d characters in all (budget %d, cap %d)"
            % (self.id(), len(out), mi.HOOK_OUTPUT_BUDGET, mi.HOOK_OUTPUT_CAP)
        )
        self.assertLessEqual(len(out), mi.HOOK_OUTPUT_BUDGET)
        found = blocks(out)["demo"]
        self.assertIn("so Claude Code would cut it", found[1])
        text = "\n".join(found)
        for i in range(110):
            self.assertIn("[Topic %d](topic_%d.md)" % (i, i), text)
        self.assertRegex(out, r"\nbox of demo: \d+ more lines? not shown; ")
        self.assertLess(out.index("=== END"), out.index("\nbox of demo:"))
        timing = [x for x in out.splitlines() if x.startswith("timing: ")]
        self.assertEqual(len(timing), 1)
        self.assertLessEqual(len(timing[0]), 600)
        self.assertTrue(timing[0].endswith("session-start.jsonl)"), timing[0])

    def test_long_setup_output_keeps_every_notice_and_the_index_still_leads(self):
        """A store that gained many skills since the machine was built: the linking step prints two routine lines per
        skill. The index comes before them; past the setup budget the routine lines are summarised, and the notices
        after them ("left alone" in the middle, a companion "something is already at" at the end) are all kept."""
        for i in range(40):
            write(self.s("skills", "extra-skill-with-a-long-name-%02d" % i, "SKILL.md"), "---\nname: s\n---\nbody\n")
        write(self.s("memory", "demo", "MEMORY.md"), index_text(80, words=40))
        self.set_env_json(
            companion_repos=[{"repo": "https://github.com/example-org/tools", "ref": "main", "dir": "tools"}]
        )
        write(self.h("companions", "tools", "README.md"), "tools\n")
        os.makedirs(os.path.join(self.base, "work", "tools"))  # something is already there: left alone, and said so
        rc, out = self.start()
        self.assertEqual(rc, 0, out)
        self.assertLessEqual(len(out), mi.HOOK_OUTPUT_BUDGET)
        summary = re.findall(
            r"\nagent-mirror: left out here to keep this hook's output within Claude Code's limit: "
            r"(\d+) routine lines \((\d+) linked\); `agent-mirror probe` shows each step's status\n",
            out,
        )
        self.assertEqual(len(summary), 1, out)
        self.assertGreater(int(summary[0][0]), 40)
        for notice in (
            "left alone: skill:alpha (reconcile)",
            "left alone: memory:demo (reconcile)",
            "companion tools: something is already at",
            "install: 82 changed",
        ):
            self.assertIn(notice, out)
        self.assertLess(out.index("=== END"), out.index("\ndependency sync ok in"))  # the setup lines follow it
        self.assertNotIn("\nlinked ~/.agents/skills/extra-skill", out)  # summarised: they would cost the index room
        self.assertLess(out.index("=== BEGIN"), 2000)  # a preview of the first 2,000 characters starts with it
        found = blocks(out)["demo"]
        for i in range(80):
            self.assertIn("[Topic %d](topic_%d.md)" % (i, i), "\n".join(found))
        for i in range(40):  # the links were made all the same
            self.assertTrue(os.path.lexists(self.h(".claude", "skills", "extra-skill-with-a-long-name-%02d" % i)))
        self.assertTrue(out.rstrip("\n").splitlines()[-1].startswith("timing: "))

    def test_a_real_shaped_index_in_a_session_with_a_box_listing_keeps_every_title_and_file_name(self):
        """The case of the first real cloud session: an 87-line index of about 17,000 bytes, on a machine set up
        before (the second session start: links in place), with a full box listing. The box listing yields its room
        down to one pointer line so that every index line keeps its complete title and file name."""
        for path in (
            self.h(".claude", "CLAUDE.md"),
            self.h(".claude", "skills", "alpha"),
            self.h(".agents", "skills", "alpha"),
            memory_dir(self.home, self.project),
        ):
            remove_tree(path) if os.path.isdir(path) else os.remove(path)  # a clean machine: nothing left alone
        write(self.s("memory", "demo", "MEMORY.md"), real_shaped_index())
        sessions = [
            {
                "id": "2026-11-%02dT10-00-00Z-cloud-%d" % (d, d),
                "label": "run-%d" % d,
                "files": 3,
                "note": "n " * 240,
                "updated": "2026-11-%02dT10:00:00Z" % d,
            }
            for d in range(1, 9)
        ]
        write(self.s("projects", "demo", "box_index.jsonl"), json.dumps({"sessions": sessions}) + "\n")
        self.init_git()  # a store clone with an upstream, as on a real machine: the pull line is the real one
        rc, out = self.start()  # the machine is set up
        self.assertEqual(rc, 0, out)
        rc, out = self.start()  # the session
        self.assertEqual(rc, 0, out)
        print("\n%s: %d characters in all (budget %d)" % (self.id(), len(out), mi.HOOK_OUTPUT_BUDGET))
        self.assertLessEqual(len(out), mi.HOOK_OUTPUT_BUDGET)
        body = [x[2:] for x in blocks(out)["demo"] if x.startswith("  ")]
        heads = [mi.parts(x)[0] for x in real_shaped_index().splitlines()]
        self.assertEqual(len(body), 87)
        for line, head in zip(body, heads):
            self.assertTrue(line.startswith(head), (line, head))
        self.assertIn("Before starting work, read the full index: %s" % self.s("memory", "demo", "MEMORY.md"), out)
        self.assertRegex(out, r"\nbox of demo: \d+ more lines? not shown; ")  # the box listing gave way
        rec = step(self.home, "memory index (demo)")
        self.assertEqual((rec["lines_by_file_name"], rec["lines_not_shown"]), (0, 0))
        self.assertEqual(rec["summaries_cut"], rec["lines_shortened"])

    def test_several_projects_a_large_index_and_a_full_box_listing_fit_together(self):
        """The budget with everything at once: three projects in one session, two large indexes (one over the
        loader limits), and a box listing with long session and folder notes."""
        session = os.path.join(self.base, "session")
        clones = (
            ("demo-clone", "https://github.com/Example/demo.git"),
            ("other", "git@github.com:example-org/other.git"),
            ("third", "https://github.com/example-org/third"),
        )
        for name, origin in clones:
            path = os.path.join(session, name)
            os.makedirs(path)
            self.git("init", "-q", cwd=path)
            self.git("remote", "add", "origin", origin, cwd=path)
        write(self.s("projects", "other", "env.json"), json.dumps({"repo": "example-org/other"}))
        write(self.s("projects", "third", "env.json"), json.dumps({"repo": "example-org/third"}))
        write(self.s("memory", "demo", "MEMORY.md"), index_text(120, words=45))
        write(self.s("memory", "other", "MEMORY.md"), index_text(60, words=20))
        write(self.s("memory", "third", "MEMORY.md"), "- [Only](only.md): one short line\n")
        sessions = [
            {
                "id": "2026-11-%02dT10-00-00Z-cloud-%d" % (d, d),
                "label": "run-%d" % d,
                "files": 3,
                "note": "n " * 240,
                "updated": "2026-11-%02dT10:00:00Z" % d,
            }
            for d in range(1, 9)
        ]
        owners = dict(
            ("folder-%02d" % i, {"machine_id": "f" * 32, "machine_name": "desk", "note": "o " * 240}) for i in range(30)
        )
        write(
            self.s("projects", "demo", "box_index.jsonl"),
            json.dumps({"sessions": sessions, "more": 4}) + "\n" + json.dumps({"owners": owners}) + "\n",
        )
        rc, out = self.run_tool("session-start", env=dict(CLOUD, CLAUDE_PROJECT_DIR=session))
        self.assertEqual(rc, 0, out)
        print("\n%s: %d characters in all (budget %d)" % (self.id(), len(out), mi.HOOK_OUTPUT_BUDGET))
        self.assertLessEqual(len(out), mi.HOOK_OUTPUT_BUDGET)
        found = blocks(out)
        self.assertEqual(sorted(found), ["demo", "other", "third"], out)
        self.assertEqual(found["third"][1], "  - [Only](only.md): one short line")  # a small index is shown whole
        self.assertIn("so Claude Code would cut it", found["demo"][1])
        for name, n in (("demo", 120), ("other", 60)):
            text = "\n".join(found[name])
            shown = [i for i in range(n) if "[Topic %d](topic_%d.md)" % (i, i) in text]
            note = [x for x in found[name] if x.startswith("agent-mirror: This copy is shortened")]
            files = [i for i in range(n) if "  - topic_%d.md" % i in text]
            if len(shown) + len(files) < n:  # what is not shown is counted, never dropped silently
                self.assertIn("the last %d lines not listed" % (n - len(shown) - len(files)), note[0])
        self.assertLess(out.index("=== BEGIN"), 2000)
        self.assertRegex(out, r"\nbox of demo: \d+ more lines? not shown; ")
        self.assertLess(
            max(out.index("=== END agent-mirror memory index: project %s" % p) for p in found),
            out.index("\nbox of demo:"),
        )


class IndexSizeWarningTest(ToolTest):
    """The loader-limit check in doctor, sync (developer machines) and the cloud block."""

    def big_index(self):
        lines = index_text(150, words=8)
        lines += "- [Very long entry](long.md): " + "detail " * 120 + "\n"
        lines += "- [Second longest](second.md): " + "detail " * 100 + "\n"
        lines += "- [Third longest](third.md): " + "detail " * 90 + "\n"
        lines += index_text(60, words=3, start=150)
        write(self.s("memory", "demo", "MEMORY.md"), lines)
        return mi.measure(self.s("memory", "demo", "MEMORY.md"))

    def test_doctor_names_the_three_longest_lines_and_the_remedy(self):
        rc, out = self.run_tool("doctor")
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r"\n  demo: \d+ bytes and 1 line\n")
        self.assertNotIn("PROBLEM  memory/demo", out)
        info = self.big_index()
        rc, out = self.run_tool("doctor")
        self.assertEqual(rc, 0, out)
        problem = [x for x in out.splitlines() if "PROBLEM  memory/demo/MEMORY.md" in x]
        self.assertEqual(len(problem), 1, out)
        lengths = [n for _, n in info["longest"]]
        self.assertIn(
            '"Very long entry" (%d characters), "Second longest" (%d characters), "Third longest" (%d characters)'
            % tuple(lengths),
            problem[0],
        )
        self.assertIn("213 lines", problem[0])
        self.assertIn("keep each index line to one short line and move detail into the memory file", problem[0])

    def test_sync_warns_once_on_a_developer_machine_and_still_syncs(self):
        self.big_index()
        self.init_git()
        write(self.s("memory", "demo", "new.md"), "---\nname: new\n---\nbody\n")
        rc, out = self.run_tool("sync", env={"CLAUDECODE": "1"})
        self.assertEqual(rc, 0, out)
        warnings = [x for x in out.splitlines() if "over Claude Code's loader limits" in x]
        self.assertEqual(len(warnings), 1, out)
        self.assertTrue(warnings[0].startswith("warning: a memory index is over"), warnings[0])
        self.assertIn("memory/demo/MEMORY.md has", warnings[0])
        self.assertIn("memory/demo/new.md", self.git("ls-files", "memory/demo"))
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.git("--git-dir", self.origin, "rev-parse", "refs/heads/main", cwd=self.base), head)
        rc, out = self.run_tool("sync", env=CLOUD)  # a cloud session prints the shortened copy instead
        self.assertNotIn("over Claude Code's loader limits", out)


class SetupMemoryLinksTest(ToolTest):
    """`cloud bootstrap` makes the memory links a session will need before the session exists."""

    def setUp(self):
        super().setUp()
        self.session = os.path.join(self.base, "sess.ion dir", "Ünïcode spot")
        os.makedirs(self.session)

    def publish(self):
        self.init_git()

    def bootstrap(self, *projects, vendor="claude"):
        flags = []
        for p in projects or ("demo",):
            flags += ["--project", p]
        return self.run_tool("cloud", "bootstrap", "--vendor", vendor, *flags, env=CLOUD, cwd=self.session)

    def stamp(self):
        return json.loads(read(self.h(".config", "agent-mirror", "bootstrap-stamp.json")))

    def mem(self, path):
        """Claude's memory folder for a path, from the slug function session-start uses."""
        return os.path.join(self.home, ".claude", "projects", claude_slug(path), "memory")

    def test_one_project_links_the_session_folder_and_its_clone_folder(self):
        self.set_env_json(repo="example-org/my.repo")
        self.publish()
        rc, out = self.bootstrap()
        self.assertEqual(rc, 0, out)
        clone = os.path.join(self.session, "my.repo")
        self.assertEqual(self.mem(clone), memory_dir(self.home, clone))
        self.assertIn("-sess-ion-dir--n-code-spot-my-repo", self.mem(clone))  # dots, spaces, non-ASCII: '-'
        self.assertLinked(self.mem(clone), self.s("memory", "demo"))
        self.assertLinked(self.mem(self.session), self.s("memory", "demo"))
        self.assertFalse(os.path.exists(clone))  # nothing is cloned: only the memory folder is linked
        rec = self.stamp()["memory_links"]
        self.assertEqual(rec["session_folder"], self.session)
        self.assertEqual(
            sorted((e["project"], e["path"], e["basis"], e["status"]) for e in rec["links"]),
            sorted(
                [("demo", clone, "assumed clone folder", "linked"), ("demo", self.session, "session folder", "linked")]
            ),
        )
        note = read(self.h("agent_setup_probe.txt"))
        self.assertIn("memory link (setup): demo for the assumed clone folder %s: " % clone, note)
        self.assertIn("memory links (setup): ok in", note)
        self.assertIn("demo for the assumed clone folder %s: linked" % clone, setup_links_summary(rec))  # for probe

    def test_several_projects_link_each_clone_folder_and_not_the_session_folder(self):
        write(self.s("projects", "other", "env.json"), json.dumps({"repo": "https://github.com/example-org/Other.git"}))
        write(self.s("memory", "other", "MEMORY.md"), "- [O](o.md): other\n")
        self.publish()
        rc, out = self.bootstrap("demo", "other")
        self.assertEqual(rc, 0, out)
        self.assertLinked(self.mem(os.path.join(self.session, "demo")), self.s("memory", "demo"))
        self.assertLinked(self.mem(os.path.join(self.session, "Other")), self.s("memory", "other"))
        self.assertFalse(os.path.lexists(self.mem(self.session)))  # several projects: none, as session-start rules
        bases = sorted(e["basis"] for e in self.stamp()["memory_links"]["links"])
        self.assertEqual(bases, ["assumed clone folder", "assumed clone folder"])

    def test_codex_gets_no_memory_link(self):
        self.publish()
        rc, out = self.bootstrap(vendor="codex")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("memory_links", self.stamp())
        self.assertFalse(os.path.lexists(self.mem(self.session)))

    def test_session_start_links_the_real_clone_when_it_differs(self):
        self.publish()
        self.bootstrap()
        assumed = os.path.join(self.session, "demo")
        real = os.path.join(self.session, "demo-renamed")
        os.makedirs(real)
        self.git("init", "-q", cwd=real)
        self.git("remote", "add", "origin", "https://github.com/Example/demo.git", cwd=real)
        rc, out = self.run_tool("session-start", env=dict(CLOUD, CLAUDE_PROJECT_DIR=self.session))
        self.assertEqual(rc, 0, out)
        self.assertLinked(self.mem(real), self.s("memory", "demo"))  # session-start is the authority
        self.assertLinked(self.mem(assumed), self.s("memory", "demo"))  # the assumed link stays, harmless
        self.assertLinked(self.mem(self.session), self.s("memory", "demo"))
        self.assertIn("demo", blocks(out))

    def test_session_start_relinks_the_session_folder_for_the_project_it_finds(self):
        write(self.s("projects", "other", "env.json"), json.dumps({"repo": "example-org/other"}))
        write(self.s("memory", "other", "MEMORY.md"), "- [O](o.md): other\n")
        self.publish()
        self.bootstrap("demo")  # one project at setup: the session folder is linked to demo
        self.assertLinked(self.mem(self.session), self.s("memory", "demo"))
        clone = os.path.join(self.session, "other")
        os.makedirs(clone)
        self.git("init", "-q", cwd=clone)
        self.git("remote", "add", "origin", "git@github.com:example-org/other.git", cwd=clone)
        rc, out = self.run_tool("session-start", env=dict(CLOUD, CLAUDE_PROJECT_DIR=self.session))
        self.assertEqual(rc, 0, out)
        self.assertLinked(self.mem(self.session), self.s("memory", "other"))
        self.assertLinked(self.mem(clone), self.s("memory", "other"))

    def test_the_drift_repair_makes_the_links_on_a_machine_built_before_them(self):
        self.publish()
        rc, out = self.bootstrap()
        self.assertEqual(rc, 0, out)
        # what a machine built by 0.5.10 looks like: a stamp without the record, and no links
        stamp = self.stamp()
        del stamp["memory_links"]
        write(self.h(".config", "agent-mirror", "bootstrap-stamp.json"), json.dumps(stamp))
        for path in (self.session, os.path.join(self.session, "demo")):
            remove_link(self.mem(path))
        elsewhere = os.path.join(self.base, "elsewhere")
        os.makedirs(elsewhere)
        rc, out = self.run_tool(
            "session-start", "--project", "demo", "--project-path", elsewhere, env=CLOUD, cwd=self.session
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("setup drift: this machine was set up without the memory links of the setup", out)
        self.assertLinked(self.mem(self.session), self.s("memory", "demo"))
        self.assertLinked(self.mem(os.path.join(self.session, "demo")), self.s("memory", "demo"))
        self.assertEqual(step(self.home, "memory links (setup)")["status"], "ok")
        self.assertIn("memory_links", self.stamp())
        self.assertLess(out.index("setup drift: this machine"), out.index("=== BEGIN"))


if __name__ == "__main__":
    unittest.main()
