"""Shared test setup: every test gets its own temp data dir, never your real one."""

import gc
import os
import tempfile
import unittest
from pathlib import Path

FIXTURE_BRAIN = Path(__file__).parent / "fixtures" / "brain"


class TempDataTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._old = {k: os.environ.get(k) for k in ("AISTACK_DATA", "AISTACK_BRAIN", "AISTACK_MACHINE")}
        os.environ["AISTACK_DATA"] = str(self.tmp / "data")
        os.environ["AISTACK_BRAIN"] = str(FIXTURE_BRAIN)
        os.environ.pop("AISTACK_MACHINE", None)

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        gc.collect()  # closes databases a test left open; Windows cannot delete an open file
        self._tmp.cleanup()
