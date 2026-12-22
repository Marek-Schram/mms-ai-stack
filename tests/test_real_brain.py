"""Tests on your REAL second brain. They run only when AISTACK_REAL_BRAIN points at it:

    AISTACK_REAL_BRAIN=~/second-brain python -m unittest tests.test_real_brain -v

The expected answers come from real notes (for example, AFTAP is defined in
notes/actuarial-retirement.md). If you move a note, update the test.
"""

import os
import tempfile
import unittest
from pathlib import Path

from aistack import trim
from aistack.brain import BrainIndex, build_context, iter_notes
from aistack.privacy import BLOCKED, CLOUD_OK, LOCAL_ONLY, Rules

REAL = os.environ.get("AISTACK_REAL_BRAIN")


@unittest.skipUnless(REAL and Path(os.path.expanduser(REAL)).is_dir(), "set AISTACK_REAL_BRAIN to run")
class RealBrainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.path.expanduser(REAL))
        cls._tmp = tempfile.TemporaryDirectory()
        cls.idx = BrainIndex(cls.root, Path(cls._tmp.name) / "brain.db")
        cls.stats = cls.idx.refresh()

    @classmethod
    def tearDownClass(cls):
        cls.idx.close()
        cls._tmp.cleanup()

    def top(self, query, n=3):
        return [h.path for h in self.idx.search(query, limit=n)]

    def test_every_note_is_indexed(self):
        on_disk = sum(1 for _ in iter_notes(self.root))
        self.assertEqual(self.stats["total"], on_disk)
        self.assertGreater(on_disk, 50)

    def test_known_answers(self):
        cases = {
            "AFTAP assets liabilities": "notes/actuarial-retirement.md",
            "lucid dreaming": "notes/lucid-dreaming.md",
            "Repel beta": "projects/repel.md",
            "Buchanan Cup": "projects/buc-cup.md",
        }
        for query, path in cases.items():
            with self.subTest(query=query):
                self.assertIn(path, self.top(query), f"{path} not in top 3 for '{query}'")

    def test_private_folders_never_cloud_ok(self):
        rules = Rules()
        for rel, _ in iter_notes(self.root):
            first = rel.split("/", 1)[0]
            if first in rules.private_folders:
                self.assertEqual(self.idx.get(rel)[1], LOCAL_ONLY, rel)
            if first == "core":
                self.assertEqual(self.idx.get(rel)[1], CLOUD_OK, rel)

    def test_no_secrets_in_brain(self):
        rules = Rules()
        flagged = []
        for rel, full in iter_notes(self.root):
            v = rules.check_text(full.read_text(encoding="utf-8", errors="replace"))
            if v.level == BLOCKED:
                flagged.append(f"{rel} ({', '.join(v.reasons)})")
        self.assertEqual(flagged, [], "notes that hold secret-like text (names only)")

    def test_context_pack_for_real_task(self):
        pack = build_context(self.idx, "Repel beta blockers", k=4, budget_chars=12000)
        self.assertEqual(pack.files[0], "core/me.md")
        self.assertIn("projects/repel.md", pack.files)
        self.assertLessEqual(pack.chars, 12000)

    def test_cloud_pack_for_real_task_is_cloud_ok(self):
        pack = build_context(self.idx, "Repel beta blockers", k=4, cloud_only=True)
        self.assertEqual(pack.privacy.level, CLOUD_OK)
        self.assertIn("projects/repel.md", pack.files)

    def test_mcp_server_on_real_brain(self):
        import json
        import subprocess
        import sys
        env = dict(os.environ, AISTACK_BRAIN=str(self.root), AISTACK_DATA=self._tmp.name)
        p = subprocess.run([sys.executable, "-m", "aistack", "mcp"], input="\n".join(json.dumps(m) for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "brain_search", "arguments": {"query": "Repel beta", "limit": 5},
                "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}},
        ]) + "\n", capture_output=True, text=True, timeout=60, env=env,
            cwd=os.path.dirname(os.path.dirname(__file__)))
        hits = json.loads(p.stdout.splitlines()[0])["result"]["structuredContent"]["hits"]
        self.assertIn("projects/repel.md", [h["path"] for h in hits])
        for h in hits:
            if h["privacy"] != "cloud-ok":
                self.assertIsNone(h["snippet"], h["path"])

    def test_trim_saves_tokens_on_real_context(self):
        pack = build_context(self.idx, "Repel beta blockers", k=4, budget_chars=12000)
        s = trim.stats(pack.text, trim.trim(pack.text))
        print(f"\n[real] trim on 'Repel beta blockers' pack: {s}")
        self.assertGreater(s["saved_pct"], 0)


if __name__ == "__main__":
    unittest.main()
