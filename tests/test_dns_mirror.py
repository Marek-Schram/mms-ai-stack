"""The second DNS server blocks what Pi-hole blocks, and a bad copy never replaces a good one."""

import gzip
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aistack import config


def load(folder, name):
    spec = importlib.util.spec_from_file_location(name, config.REPO_ROOT / folder / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mirror, report = load("scripts", "dns_mirror"), load("server", "report")


class DnsMirrorTests(unittest.TestCase):
    def test_pihole_rules_in_adguard_words(self):
        db = sqlite3.connect(":memory:")
        db.executescript("""CREATE TABLE domainlist (type, domain, enabled); CREATE TABLE gravity (domain); CREATE TABLE antigravity (domain);
            INSERT INTO domainlist VALUES (0,'ok.com',1),(1,'bad.com',1),(2,'^ok[.]',1),(3,'^ads[0-9]',1),(3,'off',0);
            INSERT INTO gravity VALUES ('one.com'),('||two.com^'),('one.com'); INSERT INTO antigravity VALUES ('||fine.com^');""")
        self.assertEqual(list(report.rules(db))[len(report.BUILT_IN):],
                         ["@@|ok.com^", "|bad.com^", "@@/^ok[.]/", "/^ads[0-9]/", "@@||fine.com^", "one.com", "||two.com^"])

    def test_the_key_can_ask_nothing_else(self):
        for word in ("", "cat /etc/passwd", "health; id"):
            with self.assertRaises(SystemExit):
                report.main(word)

    def test_copy_and_keep_the_old_one_when_the_new_one_is_bad(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HQ_DIR": tmp}):
            def serve(text):
                pack = f"import sys,gzip; sys.stdout.buffer.write(gzip.compress({text!r}.encode()))"
                (Path(tmp) / "servers.json").write_text(json.dumps(
                    {"home server": {"ip": "192.0.2.1", "report": [sys.executable, "-c", pack]}, "second": "192.0.2.2"}))
            good = "a.com\n" * 3000
            serve(good)
            mirror.main()
            path = Path(tmp) / "dns" / "pihole-rules.txt"
            self.assertEqual(path.read_text(), good)
            for bad in ("", "a.com\n" * 1200):
                serve(bad)
                with self.assertRaises(ValueError):
                    mirror.main()
            self.assertEqual(path.read_text(), good)
        self.assertRaises(gzip.BadGzipFile, mirror.new_rules, b"no", "")


if __name__ == "__main__":
    unittest.main()
