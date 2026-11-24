"""0.5.13: Claude Code's auto memory in hosted sessions.

Real Claude Code on the web sessions keep the harness's auto memory off. With CLAUDE_CODE_DISABLE_AUTO_MEMORY=0 among
the environment's variables it loads MEMORY.md through the memory link made during setup. So `cloud render` lists the
variable for Claude, and a cloud session start prints the index itself only when Claude Code does not load it.
"""

import json
import os
import re
import unittest

from helpers import setUpModule  # noqa: F401 (the sandbox guard runs first)
from helpers import ToolTest, memory_dir, read, remove_tree, write

from agent_mirror import memory_index as mi

VAR = "CLAUDE_CODE_DISABLE_AUTO_MEMORY"
CLOUD = {"AGENT_RUNTIME": "claude-cloud"}
FORCED = dict(CLOUD, **{VAR: "0"})


def last_record(home):
    with open(os.path.join(home, ".cache", "agent-mirror", "session-start.jsonl"), encoding="utf-8") as fh:
        lines = [ln for ln in fh.read().splitlines() if ln.strip()]
    return json.loads(lines[-1])


def step(home, name):
    return dict((s["name"], s["status"]) for s in last_record(home)["steps"]).get(name)


class RenderTest(ToolTest):
    """The variable among the values a Claude environment needs: names, runbook, secrets; never for Codex."""

    def setUp(self):
        super().setUp()
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", "git@github.com:example-org/agent-store.git")
        self.set_env_json(
            box={"backend": "none"}, env_var_names=["API_URL"], secrets=[{"recipe": "env", "names": ["API_URL"]}]
        )

    def render(self):
        rc, out = self.run_tool("cloud", "render", "--project", "demo")
        self.assertEqual(rc, 0, out)
        cloud = self.s("projects", "demo", "cloud")
        return (
            read(os.path.join(cloud, "claude", "env-vars.txt")).split(),
            read(os.path.join(cloud, "codex", "env-vars.txt")).split(),
            json.loads(read(os.path.join(cloud, "claude", "runbook.json"))),
            read(os.path.join(cloud, "claude", "README.md")),
            out,
        )

    def test_claude_gets_the_variable_and_codex_does_not(self):
        claude, codex, book, readme, out = self.render()
        self.assertEqual(claude[0], "%s=0" % VAR)
        self.assertNotIn(VAR, " ".join(codex))
        step = [s for s in book["steps"] if s["kind"] == "env-values"][0]
        row = [v for v in step["variables"] if v["name"] == VAR][0]
        self.assertEqual((row["recipe"], row["automatic"]), ("literal", True))
        self.assertIn("load and maintain the project's memory", row["instructions"])
        self.assertIn(
            "%s=0 is among them: it lets Claude Code load and maintain the project's memory" % VAR, step["text"]
        )
        self.assertIn("`%s`: recipe `literal` (automatic): lets Claude Code load and maintain" % VAR, readme)
        self.assertNotIn("covers %s" % VAR, out)  # covered: no warning
        rc, text = self.run_tool("cloud", "runbook", "--project", "demo", "--vendor", "claude")
        self.assertIn("%s=0 is among them" % VAR, text)

    def test_the_secrets_check_and_file_hold_it(self):
        self.render()
        rc, out = self.run_tool("cloud", "secrets", "--project", "demo", "--check", env={"API_URL": "x"})
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r"\n  %s +literal +ready\n" % VAR)
        target = os.path.join(self.base, "values", "claude.env")
        rc, out = self.run_tool("cloud", "secrets", "--project", "demo", "--out", target, env={"API_URL": "x"})
        self.assertEqual(rc, 0, out)
        self.assertIn("%s=0\n" % VAR, read(target))
        codex = os.path.join(self.base, "values", "codex.env")
        rc, out = self.run_tool(
            "cloud", "secrets", "--project", "demo", "--vendor", "codex", "--out", codex, env={"API_URL": "x"}
        )
        self.assertNotIn(VAR, read(codex))

    def test_env_json_can_leave_it_out_or_set_another_value(self):
        self.set_env_json(claude_auto_memory=False)
        claude, _, book, readme, _ = self.render()
        self.assertNotIn(VAR, " ".join(claude))
        self.assertNotIn(VAR, json.dumps(book))
        steps = readme[: readme.index("## What the setup script does")]  # the notes below mention it for everyone
        self.assertNotIn(VAR, steps)
        self.set_env_json(
            claude_auto_memory=True,
            secrets=[{"recipe": "env", "names": ["API_URL"]}, {"recipe": "literal", "name": VAR, "value": "1"}],
        )
        claude, _, book, _, out = self.render()
        self.assertIn("%s=1" % VAR, claude)  # a recipe naming the variable replaces the built-in value
        row = [v for v in book["steps"][1]["variables"] if v["name"] == VAR][0]
        self.assertFalse(row["automatic"])


class SessionDecisionTest(ToolTest):
    """Which indexes a cloud session start prints, with Claude Code's auto memory forced on or not."""

    def setUp(self):
        super().setUp()
        remove_tree(memory_dir(self.home, self.project))  # no real memory folder of this machine in the way
        self.here = ("--project", "demo", "--project-path", self.project)

    def start(self, *extra, **env):
        full = dict(CLOUD, CLAUDE_PROJECT_DIR=self.project)
        full.update(env)
        return self.run_tool("session-start", *(self.here + extra), env=full)

    def link(self):
        return memory_dir(self.home, self.project)

    def set_mode(self, value):
        meta = json.loads(read(self.s("store.json")))
        meta["cloud"] = {"print_memory_index": value}
        write(self.s("store.json"), json.dumps(meta))

    def test_forced_on_with_the_link_already_there_prints_no_block(self):
        rc, out = self.start()  # the machine is set up: the link of the project folder exists from now on
        self.assertTrue(os.path.islink(self.link()), out)
        rc, out = self.start(**{VAR: "0"})
        self.assertEqual(rc, 0, out)
        self.assertNotIn("=== BEGIN", out)
        self.assertIn(
            "\nmemory index of demo: not printed here; Claude Code's auto memory loads it (%s=0) through " % VAR, out
        )
        self.assertIn("memory index: " + self.s("memory", "demo", "MEMORY.md"), out)  # the path line stays
        self.assertNotIn("warning: the memory index of demo", out)
        self.assertEqual(step(self.home, "memory index (demo)"), "skipped (Claude Code's auto memory loads it)")
        self.assertLessEqual(len(out), mi.HOOK_OUTPUT_BUDGET)

    def test_forced_on_with_the_link_made_just_now_prints_the_block_as_the_fallback(self):
        self.assertFalse(os.path.lexists(self.link()))
        rc, out = self.start(**{VAR: "0"})
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.islink(self.link()), out)
        self.assertIn("was linked just now, after Claude Code started, so its auto memory may not have the index", out)
        self.assertIn("=== BEGIN agent-mirror memory index: project demo", out)
        self.assertLess(out.index("was linked just now"), out.index("=== BEGIN"))
        self.assertEqual(step(self.home, "memory index (demo)"), "ok")

    def test_not_forced_on_prints_the_block_and_says_how_to_turn_it_on(self):
        rc, out = self.start()
        self.assertEqual(rc, 0, out)
        self.assertIn("=== BEGIN agent-mirror memory index: project demo", out)
        self.assertIn(
            "\nagent-mirror: Claude Code's auto memory is off here; %s=0 in the environment turns it on\n" % VAR, out
        )
        rc, out = self.start(**{VAR: "1"})  # any other value is not forced on
        self.assertIn("=== BEGIN", out)

    def test_the_index_over_the_loader_limits_still_warns_when_not_printed(self):
        self.start()
        write(self.s("memory", "demo", "MEMORY.md"), "".join("- [T%d](t%d.md): x\n" % (i, i) for i in range(230)))
        rc, out = self.start(**{VAR: "0"})
        self.assertEqual(rc, 0, out)
        self.assertNotIn("=== BEGIN", out)
        self.assertRegex(out, r"\nwarning: the memory index of demo has [\d,]+ bytes and 230 lines, over Claude Code's")

    def test_the_store_setting_and_the_flag(self):
        self.start()  # links in place, so "auto" leaves the index to Claude Code below
        for value, block in (
            ("auto", False),
            (None, False),
            (True, True),
            ("always", True),
            (False, False),
            ("never", False),
        ):
            with self.subTest(value=value):
                self.set_mode(value)
                rc, out = self.start(**{VAR: "0"})
                self.assertEqual(rc, 0, out)
                self.assertEqual("=== BEGIN" in out, block, out)
                status = step(self.home, "memory index (demo)")
                if value in (False, "never"):
                    self.assertEqual(status, "skipped (store.json cloud.print_memory_index is false)")
                    self.assertNotIn("not printed here", out)
                elif block:
                    self.assertEqual(status, "ok")
        self.set_mode(True)
        rc, out = self.start("--no-memory-index", **{VAR: "0"})  # the flag wins
        self.assertNotIn("=== BEGIN", out)
        self.assertEqual(step(self.home, "memory index (demo)"), "skipped (--no-memory-index)")
        self.set_mode(False)
        rc, out = self.start()  # never: no block and no hint either
        self.assertNotIn("=== BEGIN", out)
        self.assertNotIn("auto memory is off here", out)

    def test_several_projects_in_one_session_print_every_index(self):
        """A session above several clones: its folder is linked to no project's memory, so Claude Code loads none of
        them; every index is printed, with one line saying why."""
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
        write(self.s("memory", "other", "MEMORY.md"), "- [O](o.md): other\n")
        env = dict(FORCED, CLAUDE_PROJECT_DIR=session)
        self.run_tool("session-start", env=env)
        rc, out = self.run_tool("session-start", env=env)
        self.assertEqual(rc, 0, out)
        self.assertIn("this session's folder %s is not linked to the memory of demo, other" % session, out)
        self.assertEqual(len(re.findall(r"\n=== BEGIN agent-mirror memory index", out)), 2, out)

    def test_codex_prints_the_block_whatever_the_variable(self):
        rc, out = self.start(AGENT_RUNTIME="codex-cloud", **{VAR: "0"})
        self.assertEqual(rc, 0, out)
        self.assertIn("=== BEGIN", out)
        self.assertNotIn("auto memory", out)

    def test_without_the_block_the_rest_still_fits_the_budget(self):
        self.start()
        for i in range(40):
            write(self.s("skills", "extra-skill-with-a-long-name-%02d" % i, "SKILL.md"), "---\nname: s\n---\nbody\n")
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
        rc, out = self.start(**{VAR: "0"})
        self.assertEqual(rc, 0, out)
        self.assertNotIn("=== BEGIN", out)
        self.assertLessEqual(len(out), mi.HOOK_OUTPUT_BUDGET)
        self.assertIn("box of demo: the newest 5 of 8 sessions", out)  # the box listing gets the room
        self.assertTrue(out.rstrip("\n").splitlines()[-1].startswith("timing: "))


class StateLineTest(ToolTest):
    """doctor and probe say on a cloud runtime whether auto memory is forced on."""

    def test_doctor_and_probe(self):
        for command in ("doctor", "probe"):
            with self.subTest(command=command):
                rc, out = self.run_tool(command, env=FORCED)
                self.assertEqual(rc, 0, out)
                self.assertIn("\nauto memory (Claude Code): forced on (%s=0)" % VAR, out)
                rc, out = self.run_tool(command, env=CLOUD)
                self.assertIn("\nauto memory (Claude Code): not forced on (%s is not set)" % VAR, out)
                rc, out = self.run_tool(command, env=dict(CLOUD, **{VAR: "1"}))
                self.assertIn("not forced on (%s is '1', not 0)" % VAR, out)
                rc, out = self.run_tool(command, env={"CLAUDECODE": "1", VAR: "0"})
                self.assertNotIn("auto memory (Claude Code)", out)  # a developer machine: nothing new

    def test_the_state_line_in_process(self):
        self.assertTrue(mi.auto_memory_forced({VAR: "0"}))
        self.assertTrue(mi.auto_memory_forced({VAR: " 0 "}))
        for env in ({}, {VAR: ""}, {VAR: "1"}, {VAR: "false"}):
            self.assertFalse(mi.auto_memory_forced(env), env)


if __name__ == "__main__":
    unittest.main()
