"""Setup docs and machine prompts only name commands, steps and machines that exist."""

import re
import unittest

from aistack import config, setup
from aistack.cli import COMMANDS, build_parser

ROOT = config.REPO_ROOT
DOCS = [ROOT / "docs/setup.md", ROOT / "docs/toolbox.md", *sorted((ROOT / "docs/machines").glob("*.md"))]


class DocsTests(unittest.TestCase):
    def test_every_aistack_command_in_docs_parses(self):
        parser = build_parser()
        names = {n for n, _ in COMMANDS}
        for doc in DOCS:
            for cmd in re.findall(r"`(?:AISTACK_MACHINE=\S+ )?aistack ([^`]+)`", doc.read_text()):
                args = cmd.split()
                self.assertIn(args[0], names, f"{doc.name}: aistack {cmd}")
                if args[0] in {"setup", "doctor", "index"}:
                    parser.parse_args(args)  # exits (fails the test) on a bad action or flag

    def test_step_references_exist(self):
        steps = set(re.findall(r"(?m)^## (\d+)\.", (ROOT / "docs/setup.md").read_text()))
        for doc in DOCS:
            for n in re.findall(r"docs/setup\.md step (\d+)", doc.read_text()):
                self.assertIn(n, steps, f"{doc.name} points to missing step {n}")

    def test_each_machine_prompt_matches_a_machine_file(self):
        machines = {p.stem for p in (ROOT / "config/machines").glob("*.toml")}
        prompts = {p.stem for p in (ROOT / "docs/machines").glob("*.md")}
        self.assertEqual(prompts, machines)
        for p in (ROOT / "docs/machines").glob("*.md"):
            if p.stem != "server":
                self.assertIn(f"AISTACK_MACHINE={p.stem} aistack doctor", p.read_text())

    def test_scripts_named_in_docs_exist(self):
        for doc in DOCS:
            for script in set(re.findall(r"scripts/[a-z]+\.sh", doc.read_text())):
                self.assertTrue((ROOT / script).is_file(), f"{doc.name}: {script}")

    def test_t3code_is_a_harness(self):
        self.assertIn("t3code", setup.HARNESSES)


if __name__ == "__main__":
    unittest.main()
