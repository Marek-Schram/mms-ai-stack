"""`aistack doctor --tools` on a fake home folder that looks like a real machine."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from aistack import config, toolbox

SECRET = "sk-live-THIS-MUST-NEVER-PRINT-123456"


class ToolboxTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = Path(self._tmp.name)
        self._path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(self.h / "bin")  # no CLIs found unless a test adds one
        (self.h / "bin").mkdir()
        (self.h / ".claude.json").write_text(json.dumps({
            "mcpServers": {"context7": {"url": "https://mcp.context7.com/mcp",
                                        "headers": {"Authorization": f"Bearer {SECRET}"}}},
            "projects": {"/home/m/repel-ui": {"mcpServers": {"weather": {"command": "w", "env": {"KEY": SECRET}}}}}}))
        (self.h / ".claude/skills/lock-lesson").mkdir(parents=True)
        (self.h / ".claude/skills/lock-lesson/SKILL.md").write_text("---\nname: lock-lesson\n---\n")
        (self.h / ".claude/skills/random-skill").mkdir(parents=True)
        (self.h / ".claude/skills/random-skill/SKILL.md").write_text("---\nname: random-skill\n---\n")
        (self.h / ".claude/settings.json").write_text(json.dumps(
            {"enabledPlugins": {"review@market": True, "old@market": False}}))
        (self.h / ".codex").mkdir()
        (self.h / ".codex/config.toml").write_text(f'[mcp_servers.aistack]\ncommand = "aistack"\nenv = {{ T = "{SECRET}" }}\n')
        (self.h / ".t3/userdata").mkdir(parents=True)
        (self.h / ".t3/userdata/settings.json").write_text(json.dumps({
            "mcpServers": {"aistack": {"command": "aistack"}, "chrome-devtools": {"command": "npx"},
                           "context7": {"url": "https://mcp.context7.com/mcp"}},
            "projectSettingsOverrides": {"abcdef123456": {"mcpServers": {"linear": {"enabled": False}}}}}))

    def tearDown(self):
        os.environ["PATH"] = self._path
        self._tmp.cleanup()

    def plan(self):
        return {(r["action"], r["kind"], r["name"]) for r in toolbox.plan(toolbox.scan(self.h)[0])}

    def test_finds_names_in_every_config(self):
        items = {(i.kind, i.name, i.where) for i in toolbox.scan(self.h)[0]}
        self.assertIn(("mcp", "context7", "claude (user)"), items)
        self.assertIn(("mcp", "weather", "claude (project repel-ui)"), items)
        self.assertIn(("mcp", "aistack", "codex"), items)
        self.assertIn(("mcp", "chrome-devtools", "t3 (every project)"), items)
        self.assertIn(("plugin", "review@market", "claude"), items)
        self.assertNotIn(("plugin", "old@market", "claude"), items)  # turned off
        self.assertFalse(any(n == "linear" for _, n, _ in items))   # a project only switched it off

    def test_plan_rows(self):
        p = self.plan()
        self.assertIn(("move", "mcp", "chrome-devtools"), p)  # only repel uses it
        self.assertIn(("double", "mcp", "context7"), p)       # claude and t3 both have it
        self.assertIn(("review", "mcp", "weather"), p)
        self.assertIn(("review", "skill", "random-skill"), p)
        self.assertIn(("review", "plugin", "review@market"), p)
        self.assertIn(("keep", "mcp", "aistack"), p)
        self.assertIn(("keep", "skill", "lock-lesson"), p)
        self.assertIn(("missing", "cli", "gh"), p)
        rows = toolbox.plan(toolbox.scan(self.h)[0])
        self.assertEqual(rows[0]["action"], "move")  # most important first

    def test_cli_on_path_is_found(self):
        gh = self.h / "bin" / ("gh.cmd" if os.name == "nt" else "gh")
        gh.write_text("#!/bin/sh\n")
        gh.chmod(0o755)
        self.assertIn(("keep", "cli", "gh"), self.plan())

    def test_never_prints_a_secret_and_changes_nothing(self):
        before = {p: p.read_bytes() for p in self.h.rglob("*") if p.is_file()}
        text = toolbox.report(self.h) + toolbox.report(self.h, as_json=True)
        self.assertNotIn(SECRET, text)
        self.assertNotIn("Bearer", text)
        self.assertEqual(before, {p: p.read_bytes() for p in self.h.rglob("*") if p.is_file()})

    def test_broken_files_give_notes_not_crashes(self):
        (self.h / ".t3/userdata/settings.json").write_text("{not json")
        (self.h / ".codex/config.toml").write_text("not = [toml")
        items, notes = toolbox.scan(self.h)
        self.assertTrue(any("T3 Code" in n for n in notes))
        self.assertTrue(any("codex" in n for n in notes))
        self.assertFalse(any(i.where.startswith(("t3", "codex")) for i in items))

    def test_empty_home(self):
        empty = self.h / "empty"
        empty.mkdir()
        items, notes = toolbox.scan(empty)
        self.assertEqual(items, [])
        self.assertTrue(any("WSL" in n for n in notes))
        self.assertIn(("missing", "mcp", "aistack"),
                      {(r["action"], r["kind"], r["name"]) for r in toolbox.plan(items)})

    def test_cli_command_runs(self):
        r = subprocess.run([sys.executable, "-m", "aistack", "doctor", "--tools", "--json"],
                           capture_output=True, text=True, cwd=config.REPO_ROOT,
                           env=dict(os.environ, HOME=str(self.h), USERPROFILE=str(self.h), PATH=self._path))
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertIn("plan", data)
        self.assertNotIn(SECRET, r.stdout)


if __name__ == "__main__":
    unittest.main()
