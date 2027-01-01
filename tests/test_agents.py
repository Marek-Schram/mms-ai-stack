"""Per-project Hermes agents: config/agents.toml -> agents/<name>/.

The real config and the committed agents/ folder are checked here, and each
agent's aistack MCP entry is started exactly as Hermes would start it."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from aistack import agents, config
from aistack.privacy import BLOCKED, Rules

from .helpers import FIXTURE_BRAIN, TempDataTest
from .test_mcp import META

ROOT = config.REPO_ROOT


class RealConfigTests(unittest.TestCase):
    def setUp(self):
        self.agents = agents.load_agents()
        self.catalog = agents.load_catalog()
        self.skills = list(agents.skill_info())

    def test_real_config_is_valid_and_lean(self):
        self.assertTrue(any(a.default for a in self.agents))
        for a in self.agents:
            self.assertLessEqual(len(a.mcp), agents.MAX_MCP, a.name)
            self.assertIn("aistack", a.mcp, f"{a.name} should reach the second brain")

    def test_committed_agents_folder_is_up_to_date(self):
        self.assertEqual(agents.build(check=True), [], "run `aistack setup agents`")
        named = sorted(a.name for a in self.agents if not a.default)
        self.assertEqual(sorted(p.name for p in (ROOT / "agents").iterdir() if p.is_dir()), named)

    def test_each_folder_is_a_hermes_distribution(self):
        for a in self.agents:
            if a.default:
                continue
            folder = ROOT / "agents" / a.name
            dist = json.loads((folder / "distribution.yaml").read_text())
            self.assertEqual(dist["name"], a.name)  # Hermes installs to ~/.hermes/profiles/<name>
            cfg = json.loads((folder / "config.yaml").read_text())
            self.assertEqual(list(cfg["mcp_servers"]), a.mcp)
            hidden = {s.removeprefix(agents.SKILL_PREFIX) for s in cfg["skills"]["disabled"]}
            self.assertEqual(hidden | set(a.skills), set(self.skills))
            self.assertFalse(hidden & set(a.skills))
            self.assertIn("Never send, post, pay", (folder / "SOUL.md").read_text())

    def test_no_secrets_in_agent_files(self):
        rules = Rules()
        for path in (ROOT / "agents").rglob("*"):
            if path.is_file():
                self.assertNotEqual(rules.check_text(path.read_text()).level, BLOCKED, path)

    def test_usage_table_lists_every_item_once(self):
        rows = agents.usage_table()[2:]
        names = [r.split("|")[2].strip(" `") for r in rows]
        expected = list(self.catalog["mcp"]) + list(self.catalog["cli"]) + self.skills
        self.assertEqual(names, expected)
        repel = next(r for r in rows if "`chrome-devtools`" in r)
        self.assertTrue(repel.rstrip(" |").endswith("repel"))

    def test_default_block_yaml_shape(self):
        main = next(a for a in self.agents if a.default)
        block = agents.default_block(main, self.catalog, self.skills)
        self.assertIn('mcp_servers:\n  aistack:\n    command: "aistack"\n', block)
        self.assertIn('args: ["mcp", "--src", "hermes-main"]', block)


class T3CodeBlockTests(unittest.TestCase):
    def test_block_has_shared_json_and_project_extras(self):
        block = agents.t3code_block()
        start = block.index("{")
        end = block.index("\n}\n") + 2
        shared = json.loads(block[start:end])["mcpServers"]
        self.assertEqual(list(shared), ["aistack"])  # every agent uses it, so every project gets it
        self.assertEqual(shared["aistack"]["args"], ["mcp", "--src", "t3code"])
        self.assertNotIn("timeout", shared["aistack"])  # Hermes-only keys stay out of T3 Code
        repel = next(line for line in block.splitlines() if line.startswith("#   repel-ui:"))
        extras = json.loads(repel.split(":", 1)[1])
        self.assertEqual(sorted(extras), ["chrome-devtools", "context7"])
        self.assertIn("Hermes Repel: `-p`, `repel`, `acp`", block)


class AgentMcpStartsTests(TempDataTest):
    """Start each agent's aistack server with the exact args from its config.yaml."""

    def test_each_agent_server_answers_and_tags_notes(self):
        brain = self.tmp / "brain"
        shutil.copytree(FIXTURE_BRAIN, brain)
        env = dict(os.environ, AISTACK_BRAIN=str(brain))
        for folder in sorted((ROOT / "agents").iterdir()):
            entry = json.loads((folder / "config.yaml").read_text())["mcp_servers"]["aistack"]
            self.assertEqual(entry["command"], "aistack")
            cmd = [sys.executable, "-m", "aistack", *entry["args"]]  # `aistack` = this module
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, env=env, cwd=ROOT)
            try:
                p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                    "name": "brain_note", "arguments": {"text": f"Test note from {folder.name}", "stated": False},
                    "_meta": META}}) + "\n")
                p.stdin.flush()
                r = json.loads(p.stdout.readline())
                self.assertFalse(r["result"]["isError"], r)
            finally:
                p.stdin.close()
                p.wait(timeout=5)
                p.stdout.close()
                p.stderr.close()
            self.assertRegex((brain / "inbox/inbox.md").read_text(),
                                 rf"\[src: hermes-{folder.name} \d{{4}}-\d{{2}}-\d{{2}} \| inferred\]")


class BadConfigTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg = Path(self._tmp.name)
        shutil.copy(ROOT / "config" / "catalog.toml", self.cfg / "catalog.toml")

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, text):
        (self.cfg / "agents.toml").write_text(text)

    def test_every_problem_is_reported(self):
        self.write("""
[agents.Bad_Name]
description = "x"
[agents.heavy]
description = "too many servers"
mcp = ["aistack", "context7", "chrome-devtools", "aistack"]
[agents.typo]
description = "unknown names"
mcp = ["githb"]
clis = ["nope"]
skills = ["no-such-skill"]
[agents.a]
default = true
description = "one"
[agents.bb]
default = true
description = "two"
""")
        with self.assertRaises(agents.AgentError) as e:
            agents.load_agents(self.cfg)
        msg = str(e.exception)
        for part in ("Bad_Name: name", "heavy: 4 MCP servers", "heavy: mcp list has a duplicate",
                     "unknown mcp 'githb'", "unknown cli 'nope'", "unknown skill 'no-such-skill'",
                     "only one agent can be default"):
            self.assertIn(part, msg)

    def test_build_writes_new_agent_and_flags_removed_one(self):
        self.write('[agents.notes]\ndescription = "Notes only"\nmcp = ["aistack"]\nskills = ["brain-search"]\n')
        out = self.cfg / "agents"
        (out / "old-project").mkdir(parents=True)
        changed = agents.build(out, config_dir=self.cfg)
        self.assertIn("agents/notes/config.yaml", changed)
        self.assertIn("agents/old-project (not in agents.toml: delete it)", changed)
        self.assertTrue((out / "old-project").exists())  # flagged, never deleted
        self.assertEqual(agents.build(out, check=True, config_dir=self.cfg),
                         ["agents/old-project (not in agents.toml: delete it)"])


if __name__ == "__main__":
    unittest.main()
