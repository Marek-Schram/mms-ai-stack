"""Tests for config files, CLIProxyAPI terms checks, Hermes setup, CLI and INDEX."""

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from aistack import cli, config, index_gen, proxy, setup

from .helpers import TempDataTest

VALID_CAP_SOURCES = {"official-estimate", "measured", "none-published"}


class ConfigTests(unittest.TestCase):
    def test_every_lane_is_complete(self):
        lanes = config.load_lanes()["lanes"]
        need = {"plan", "kind", "privacy", "strengths", "rank", "window_hours", "cap_source", "terms", "proxy_ok"}
        for name, spec in lanes.items():
            with self.subTest(lane=name):
                self.assertFalse(need - spec.keys(), f"missing {need - spec.keys()}")
                self.assertIn(spec["cap_source"], VALID_CAP_SOURCES)
                self.assertIn(spec["kind"], {"cli", "http"})
                if spec["kind"] == "cli":
                    self.assertIn("{prompt}", spec["command"])
                if spec["privacy"] == "cloud":
                    self.assertTrue(spec["terms_url"].startswith("https://"), "cloud lane needs a terms source")
                if spec["cap_source"] == "official-estimate":
                    self.assertTrue(spec["cap_url"].startswith("https://"))

    def test_no_plan_login_goes_through_the_proxy(self):
        for name, spec in config.load_lanes()["lanes"].items():
            if spec["privacy"] == "cloud" and spec["kind"] == "cli":
                self.assertFalse(spec["proxy_ok"], name)

    def test_machines_load_and_have_endpoints(self):
        names = {m.name for m in config.list_machines()}
        self.assertEqual(names, {"mac-mini", "zenbook", "surface", "server"})
        for m in config.list_machines():
            self.assertIn("local_llm", m.endpoints)
            self.assertIn("cliproxy", m.endpoints)

    def test_machine_env_override(self):
        os.environ["AISTACK_MACHINE"] = "zenbook"
        try:
            self.assertEqual(config.current_machine().name, "zenbook")
        finally:
            os.environ.pop("AISTACK_MACHINE")


class ProxyTests(TempDataTest):
    def test_banned_oauth_in_config_is_found(self):
        text = "config-version: 8\noauth:\n  claude:\n    - name: x\n  codex:\n    - name: y\napi-keys:\n  gemini:\n"
        found = {f.channel: f.status for f in proxy.check_config_text(text)}
        self.assertEqual(found, {"claude": "banned", "codex": "unclear"})

    def test_commented_oauth_is_ignored(self):
        self.assertEqual(proxy.check_config_text("oauth:\n#  claude:\n"), [])

    def test_auth_dir_reads_names_only(self):
        d = self.tmp / "auth"
        d.mkdir()
        (d / "claude-me.json").write_text("SECRET")
        (d / "antigravity-me.json").write_text("SECRET")
        (d / "notes.txt").write_text("x")
        found = proxy.check_auth_dir(d)
        self.assertEqual(sorted(f.channel for f in found), ["antigravity", "claude"])
        self.assertTrue(all("SECRET" not in f.why for f in found))

    def test_rendered_config_has_no_plan_logins_and_no_real_keys(self):
        os.environ.pop("GEMINI_API_KEY", None)
        text = proxy.render_config()
        self.assertEqual(proxy.check_config_text(text), [])
        self.assertIn("REPLACE_WITH", text)
        self.assertIn("alias: \"local-qwen\"", text)

    def test_cli_writes_proxy_config_private(self):
        out = self.tmp / "cpa" / "config.yaml"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["proxy", "config", "--out", str(out)]), 0)
        self.assertIn("api-keys", out.read_text())
        if os.name == "nt":
            self.skipTest("Windows has no file modes; the proxy runs on the Mac mini")
        self.assertEqual(oct(out.stat().st_mode & 0o777), "0o600")


class SetupTests(TempDataTest):
    def test_skills_have_frontmatter(self):
        for name in setup.skill_names():
            text = (setup.SKILLS_SRC / name / "SKILL.md").read_text()
            with self.subTest(skill=name):
                self.assertTrue(text.startswith("---\n"))
                self.assertIn(f"name: {name}", text)
                self.assertIn("description:", text)

    def test_sync_copies_with_prefix_and_matching_name(self):
        for target in setup.TARGETS:
            with self.subTest(target=target):
                written = setup.sync_skills(target, self.tmp / target)
                self.assertEqual(len(written), len(setup.skill_names()))
                for folder in written:
                    self.assertTrue(folder.name.startswith("aistack-") or folder.name in setup.PLAIN)
                    self.assertFalse(folder.is_symlink())
                    self.assertIn(f"name: {folder.name}\n", (folder / "SKILL.md").read_text())

    def test_sync_replaces_old_copy_and_keeps_other_skills(self):
        base = self.tmp / "skills"
        (base / "my-own-skill").mkdir(parents=True)
        (base / "aistack-brain-search").mkdir()
        (base / "aistack-brain-search" / "stale.txt").write_text("old")
        setup.sync_skills("claude", base)
        self.assertTrue((base / "my-own-skill").is_dir())
        self.assertFalse((base / "aistack-brain-search" / "stale.txt").exists())

    def test_mcp_config_for_every_harness(self):
        for h in setup.HARNESSES:
            with self.subTest(harness=h):
                self.assertIn("aistack", setup.mcp_config(h))
                self.assertIn("mcp", setup.mcp_config(h))
        with self.assertRaises(ValueError):
            setup.mcp_config("nope")

    def test_config_block_uses_machine_proxy(self):
        m = config.Machine("zenbook", endpoints={"cliproxy": "http://mac-mini:8317/v1"})
        block = setup.hermes_config_block(m)
        self.assertIn("base_url: http://mac-mini:8317/v1", block)
        self.assertIn("key_env: AISTACK_PROXY_KEY", block)


class LaneRunTests(unittest.TestCase):
    def test_timeout_kills_child_processes(self):
        import tempfile
        import time

        from aistack import lanes
        with tempfile.TemporaryDirectory() as tmp:
            beat = Path(tmp) / "beat"  # the grandchild writes here as long as it lives
            child = ("import time\nfor _ in range(300):\n"
                     f"    open({str(beat)!r}, 'a').write('x')\n    time.sleep(0.1)")
            parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
            ok, msg = lanes.run_cli([sys.executable, "-c", parent], timeout=3)
            self.assertFalse(ok)
            self.assertIn("timed out", msg)
            time.sleep(0.3)
            size = beat.stat().st_size
            self.assertGreater(size, 0)
            time.sleep(0.6)
            self.assertEqual(beat.stat().st_size, size, "a child process survived the timeout")

    def test_a_prompt_is_never_given_to_a_cmd_script(self):
        from unittest import mock

        from aistack import lanes
        with mock.patch.object(lanes.shutil, "which", return_value="C:/npm/codex.CMD"), \
             mock.patch.object(lanes.subprocess, "Popen") as popen, self.assertRaises(lanes.LaneMissing):
            lanes.run_cli(["codex", "x & calc"])
        popen.assert_not_called()

    def test_missing_program_is_reported_not_crashed(self):
        from aistack import lanes
        with self.assertRaises(lanes.LaneMissing):
            lanes.run_cli(["no-such-aistack-program-xyz", "hi"])

    def test_cli_lane_returns_output(self):
        from aistack import lanes
        self.assertEqual(lanes.run_cli([sys.executable, "-c", "print('ok')"]), (True, "ok"))


class CliTests(TempDataTest):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(list(args))
        return code, buf.getvalue()

    def test_every_command_has_a_parser(self):
        parser = cli.build_parser()
        choices = parser._subparsers._group_actions[0].choices  # noqa: SLF001
        self.assertEqual(set(choices), {n for n, _ in cli.COMMANDS})

    def test_search_cli(self):
        code, out = self.run_cli("search", "AFTAP")
        self.assertEqual(code, 0)
        self.assertIn("notes/pensions.md", out)

    def test_search_hides_private_snippets_by_default(self):
        _, out = self.run_cli("search", "pause card", "-n", "10")
        self.assertNotIn("Pricing ideas", out)  # text of the private note
        self.assertIn("projects/secret-plan.md", out)
        _, out = self.run_cli("search", "pause card", "-n", "10", "--show-private")
        self.assertIn("Pricing", out)

    def test_run_with_private_context_stays_local(self):
        code, out = self.run_cli("route", "pause card pricing", "--context")
        self.assertIn('"lane": "local-qwen"', out)

    def test_run_is_dry_by_default(self):
        code, out = self.run_cli("run", "fix this bug")
        self.assertEqual(code, 0)
        self.assertIn("dry run", out)

    def test_privacy_cli_blocks_secret(self):
        code, _ = self.run_cli("privacy", "--text", "sk-ant-" + "z" * 30)
        self.assertEqual(code, 2)

    def test_run_on_missing_lane_logs_nothing(self):
        os.environ["PATH"], old = "/nonexistent", os.environ["PATH"]
        try:
            code, out = self.run_cli("run", "fix this bug", "--lane", "codex", "--yes")
        finally:
            os.environ["PATH"] = old
        self.assertEqual(code, 3)
        self.assertIn("Nothing was logged", out)
        from aistack.usage import Ledger
        self.assertEqual(Ledger().used("codex", 5), 0)

    def test_index_is_current(self):
        self.assertTrue(index_gen.write(check=True), "run `python -m aistack index`")


if __name__ == "__main__":
    unittest.main()
