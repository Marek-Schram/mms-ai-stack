"""Run a job on a lane, or show the exact command first (dry run is the default)."""

from __future__ import annotations

import json
import os
import shutil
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


def run(spec: dict, prompt: str, timeout: int = 600) -> tuple[bool, str]:
    if spec["kind"] == "cli":
        proc = subprocess.run(build_command(spec, prompt), capture_output=True, text=True, timeout=timeout)
        out = proc.stdout if proc.returncode == 0 else (proc.stdout + proc.stderr)
        return proc.returncode == 0, out.strip()
    url = endpoint_url(spec)
    if not url:
        return False, f"no '{spec['endpoint']}' endpoint for this machine"
    body = json.dumps({"model": spec["model"], "messages": [{"role": "user", "content": prompt}]}).encode()
    headers = {"Content-Type": "application/json", **_auth_headers(spec)}
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
        return True, data["choices"][0]["message"]["content"].strip()
    except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
        return False, f"{url}: {exc}"
