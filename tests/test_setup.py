"""Tests for config files, CLIProxyAPI terms checks, Hermes setup, CLI and INDEX."""

import io
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from aistack import cli, config, hermes, index_gen, proxy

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
        self.assertEqual(names, {"mac-mini", "zenbook", "server"})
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
        self.assertEqual(oct(out.stat().st_mode & 0o777), "0o600")


class HermesTests(TempDataTest):
    def test_skills_have_frontmatter(self):
        for name in hermes.skill_names():
            text = (hermes.SKILLS_SRC / name / "SKILL.md").read_text()
            with self.subTest(skill=name):
                self.assertTrue(text.startswith("---\n"))
                self.assertIn(f"name: {name}", text)
                self.assertIn("description:", text)

    def test_install_copies_with_prefix(self):
        written = hermes.install_skills(self.tmp / "skills")
        self.assertEqual(len(written), len(hermes.skill_names()))
        self.assertTrue(all(p.name.startswith("aistack-") for p in written))

    def test_config_block_uses_machine_proxy(self):
        m = config.Machine("zenbook", endpoints={"cliproxy": "http://mac-mini:8317/v1"})
        block = hermes.config_block(m)
        self.assertIn("base_url: http://mac-mini:8317/v1", block)
        self.assertIn("key_env: AISTACK_PROXY_KEY", block)


class LaneRunTests(unittest.TestCase):
    def test_timeout_kills_child_processes(self):
        import subprocess
        import time

        from aistack import lanes
        marker = f"aistack-orphan-test-{os.getpid()}"
        ok, msg = lanes.run_cli(["bash", "-c", f"(exec -a {marker} sleep 30) & sleep 30"], timeout=1)
        self.assertFalse(ok)
        self.assertIn("timed out", msg)
        time.sleep(0.3)
        left = subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True).stdout.strip()
        self.assertEqual(left, "", "a child process survived the timeout")

    def test_missing_program_is_reported_not_crashed(self):
        from aistack import lanes
        with self.assertRaises(lanes.LaneMissing):
            lanes.run_cli(["no-such-aistack-program-xyz", "hi"])

    def test_cli_lane_returns_output(self):
        from aistack import lanes
        self.assertEqual(lanes.run_cli(["echo", "ok"]), (True, "ok"))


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
