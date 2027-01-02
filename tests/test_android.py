"""The phone app: it tells him once per decision, and the public code holds no address."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from aistack import config

APP = config.REPO_ROOT / "android"
CHECK = """package hq.board;
import java.util.*;
class Check {
    static void same(Object got, Object want) { if (!got.equals(want)) throw new AssertionError(got + " is not " + want); }
    public static void main(String[] a) {
        Set<String> none = Set.of(), told = Waiting.remember(none, List.of("a", "b"), true);
        same(Waiting.fresh(none, List.of("a", "b")), Set.of("a", "b"));
        same(Waiting.fresh(told, List.of("a", "b")), none);          // still open: silent
        same(Waiting.fresh(told, List.of("a", "c")), Set.of("c"));   // only the new one
        Set<String> outage = Waiting.remember(told, List.of("a"), false);
        same(Waiting.fresh(outage, List.of("a", "b")), none);        // b was hidden by an outage: not news
        Set<String> answered = Waiting.remember(told, List.of("a"), true);
        same(Waiting.fresh(answered, List.of("a", "b")), Set.of("b")); // b came back after an answer: news
        System.out.print("good");
    }
}
"""


class AppTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("javac") and subprocess.run(["javac", "-version"], capture_output=True).returncode == 0, "no Java here")
    def test_he_is_told_once_per_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Check.java").write_text(CHECK)
            subprocess.run(["javac", "-d", tmp, str(APP / "src/hq/board/Waiting.java"), f"{tmp}/Check.java"], check=True)
            ran = subprocess.run(["java", "-cp", tmp, "hq.board.Check"], capture_output=True, text=True)
        self.assertEqual((ran.stdout, ran.stderr), ("good", ""))

    def test_the_public_code_names_no_private_address(self):
        for path in (p for p in APP.rglob("*") if p.is_file()):
            with self.subTest(path=path.name):
                self.assertIsNone(re.search(r"[\w-]+\.ts\.net|100\.\d+\.\d+\.\d+", path.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
