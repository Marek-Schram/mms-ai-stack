"""scripts/install.sh runs against a fake Python, so no network and no real pip."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from aistack import config

SCRIPT = config.REPO_ROOT / "scripts" / "install.sh"

# A fake interpreter. It logs each call and acts as STUB_* tells it.
FAKE_PY = r"""#!/usr/bin/env bash
echo "py $*" >> "$STUB_LOG"
case "$1" in
  --version) echo "Python $STUB_VERSION"; exit 0 ;;
  -c) [ "$STUB_NEW_ENOUGH" = 1 ]; exit $? ;;
esac
if [ "$1 $2 $3" = "-m pip install" ]; then
  if [ "$4" = "--user" ] && [ "$STUB_PIP" = refuse ]; then
    echo "error: externally-managed-environment" >&2; exit 1
  fi
  [ -n "${STUB_VENV_DIR:-}" ] && touch "$STUB_VENV_DIR/bin/aistack" && chmod +x "$STUB_VENV_DIR/bin/aistack"
  exit 0
fi
if [ "$1 $2" = "-m venv" ]; then
  [ "$STUB_VENV" = fail ] && { echo "ensurepip is not available" >&2; exit 1; }
  mkdir -p "$3/bin"
  { echo '#!/usr/bin/env bash'; echo "STUB_VENV_DIR='$3' exec '$0' \"\$@\""; } > "$3/bin/python"
  chmod +x "$3/bin/python"; exit 0
fi
exit 0
"""


@unittest.skipIf(os.name == "nt", "install.sh is for Mac and Linux; Windows installs with py -m venv and pip")
class InstallTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        t = Path(self._tmp.name)
        self.home, self.log = t / "home", t / "calls.log"
        self.home.mkdir()
        self.py = t / "fakepy"
        self.py.write_text(FAKE_PY)
        self.py.chmod(0o755)
        self.venv, self.bin = self.home / ".venvs/aistack", self.home / ".local/bin"
        self.env = dict(os.environ, HOME=str(self.home), AISTACK_PYTHON=str(self.py),
                        STUB_LOG=str(self.log), STUB_VERSION="3.12.3", STUB_NEW_ENOUGH="1",
                        STUB_PIP="ok", STUB_VENV="ok")

    def tearDown(self):
        self._tmp.cleanup()

    def run_script(self, **env):
        r = subprocess.run(["bash", str(SCRIPT)], env=dict(self.env, **env),
                           capture_output=True, text=True)
        calls = self.log.read_text() if self.log.exists() else ""
        return r, calls

    def test_user_install_when_pip_allows_it(self):
        r, calls = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("-m pip install --user -e .", calls)
        self.assertNotIn("-m venv", calls)
        self.assertFalse(self.venv.exists())

    def test_refused_user_install_falls_back_to_a_venv(self):
        r, calls = self.run_script(STUB_PIP="refuse")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"-m venv {self.venv}", calls)
        link = self.bin / "aistack"
        self.assertTrue(link.is_symlink())
        self.assertEqual(Path(os.readlink(link)), self.venv / "bin/aistack")
        self.assertIn("venv", r.stdout)
        self.assertNotIn("--break-system-packages", calls)

    def test_old_python_stops_with_a_fix_line(self):
        r, calls = self.run_script(STUB_NEW_ENOUGH="0", STUB_VERSION="3.9.6")
        self.assertEqual(r.returncode, 1)
        self.assertIn("3.11", r.stderr)
        self.assertIn("brew install", r.stderr)
        self.assertNotIn("pip install", calls)

    def test_venv_failure_names_the_apt_package(self):
        r, _ = self.run_script(STUB_PIP="refuse", STUB_VENV="fail")
        self.assertEqual(r.returncode, 1)
        self.assertIn("python3-venv", r.stderr)


if __name__ == "__main__":
    unittest.main()
