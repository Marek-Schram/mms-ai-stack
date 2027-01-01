"""Run a job on a lane, or show the exact command first (dry run is the default)."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import urllib.error
import urllib.request

from . import config


def build_command(spec: dict, prompt: str) -> list[str]:
    return [prompt if part == "{prompt}" else part for part in spec["command"]]


def endpoint_url(spec: dict) -> str | None:
    env = os.environ.get(f"AISTACK_ENDPOINT_{spec['endpoint'].upper()}")
    return env or config.endpoint(spec["endpoint"])


def is_up(name: str, spec: dict, timeout: float = 2.0) -> tuple[bool, str]:
    """Cheap reachability check: binary on PATH, or GET {base}/models answers."""
    if spec["kind"] == "cli":
        exe = spec["command"][0]
        path = shutil.which(exe)
        return (bool(path), path or f"{exe} not on PATH")
    url = endpoint_url(spec)
    if not url:
        return False, f"no '{spec['endpoint']}' endpoint for this machine"
    try:
        req = urllib.request.Request(url.rstrip("/") + "/models", headers=_auth_headers(spec))
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200, f"{url} answered {resp.status}"
    except (urllib.error.URLError, OSError) as exc:
        return False, f"{url}: {getattr(exc, 'reason', exc)}"


def _auth_headers(spec: dict) -> dict:
    key_env = spec.get("key_env") or f"AISTACK_KEY_{spec['endpoint'].upper()}"
    key = os.environ.get(key_env)
    return {"Authorization": f"Bearer {key}"} if key else {}


class LaneMissing(Exception):
    """The lane's program or endpoint is not on this machine. Nothing was used."""


def _kill_tree(pid: int) -> None:
    if os.name == "nt":  # no process groups there
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run_cli(cmd: list[str], timeout: int = 600) -> tuple[bool, str]:
    """Run a lane CLI in its own process group. On timeout, kill the whole group so
    no child (a stuck grep, a dev server) keeps eating RAM after the job ends."""
    exe = shutil.which(cmd[0])
    if not exe:
        raise LaneMissing(f"{cmd[0]} is not installed or not on PATH")
    if exe.lower().endswith((".cmd", ".bat")):  # cmd.exe would run parts of the prompt as commands
        raise LaneMissing(f"{cmd[0]} is a .cmd script here, and a prompt cannot be passed to it safely")
    proc = subprocess.Popen([exe, *cmd[1:]], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding="utf-8", errors="replace", start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        proc.communicate()
        return False, f"timed out after {timeout}s; killed the job and its child processes"
    return proc.returncode == 0, (out if proc.returncode == 0 else out + err).strip()


def run(spec: dict, prompt: str, timeout: int = 600) -> tuple[bool, str]:
    if spec["kind"] == "cli":
        return run_cli(build_command(spec, prompt), timeout)
    url = endpoint_url(spec)
    if not url:
        raise LaneMissing(f"no '{spec['endpoint']}' endpoint for this machine")
    body = json.dumps({"model": spec["model"], "messages": [{"role": "user", "content": prompt}]}).encode()
    headers = {"Content-Type": "application/json", **_auth_headers(spec)}
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
        return True, data["choices"][0]["message"]["content"].strip()
    except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
        return False, f"{url}: {exc}"
