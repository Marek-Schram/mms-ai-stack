"""CLIProxyAPI: write a config with only the routes the provider terms allow,
and check an existing setup for routes they ban.

CLIProxyAPI (github.com/router-for-me/CLIProxyAPI) turns many backends into one
OpenAI-compatible endpoint. Hermes then points at that one endpoint.

Terms by CLIProxyAPI channel were checked on 2026-12-21. Sources: docs/terms.md.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# channel -> (status, why, source)
TERMS: dict[str, tuple[str, str, str]] = {
    "claude": (
        "banned",
        "Claude Free/Pro/Max OAuth may not be used or routed in other tools.",
        "https://code.claude.com/docs/en/legal-and-compliance",
    ),
    "antigravity": (
        "banned",
        "Antigravity OAuth tokens outside the official runtime, or the harness as a raw model proxy.",
        "https://antigravity.google/terms",
    ),
    "gemini-cli": (
        "banned",
        "Piggybacking on Gemini CLI OAuth with third-party tools or proxies (maintainer post, Feb 27, 2026).",
        "https://github.com/google-gemini/gemini-cli/discussions/20632",
    ),
    "codex": (
        "unclear",
        "ChatGPT plan sign-in is allowed only in OpenAI partner apps. Hermes is a partner; CLIProxyAPI is not listed.",
        "https://thenewstack.io/sign-in-with-chatgpt/",
    ),
    "aistudio": (
        "unclear",
        "Google account login to AI Studio through a proxy is not covered by a public statement. Use an API key.",
        "https://ai.google.dev/gemini-api/terms",
    ),
    "copilot": (
        "unclear",
        "GitHub Copilot plan routed through a proxy: no public statement found. Ask before use.",
        "https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features",
    ),
    "api-key": (
        "allowed",
        "Provider API keys and your own local models are the official route for other tools.",
        "https://ai.google.dev/gemini-api/terms",
    ),
}

# File-name prefixes CLIProxyAPI uses for saved logins in its auth dir.
_AUTH_PREFIX = {
    "claude": "claude", "anthropic": "claude",
    "antigravity": "antigravity",
    "gemini": "gemini-cli",
    "codex": "codex", "openai": "codex",
    "aistudio": "aistudio",
    "copilot": "copilot", "github": "copilot",
}

_OAUTH_CHANNELS = {"claude", "antigravity", "codex", "aistudio", "copilot", "vertex", "kimi", "xai", "meta", "devin"}


@dataclass
class Finding:
    where: str
    channel: str
    status: str
    why: str
    source: str


def _status(channel: str) -> tuple[str, str, str]:
    return TERMS.get(channel, ("unclear", "No terms check yet for this channel.", ""))


def check_config_text(text: str, where: str = "config.yaml") -> list[Finding]:
    """Find OAuth channels configured under the top-level `oauth:` block."""
    findings, in_oauth = [], False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line:
            continue
        if not line.startswith((" ", "\t")):
            in_oauth = line.startswith("oauth:")
            continue
        if in_oauth:
            key = line.strip().rstrip(":").strip("- ")
            if key in _OAUTH_CHANNELS and line.strip().endswith(":"):
                st, why, src = _status(key)
                findings.append(Finding(where, key, st, why, src))
    return findings


def check_auth_dir(auth_dir: Path) -> list[Finding]:
    """Saved logins. Reads file names only, never file contents."""
    findings = []
    if not auth_dir.is_dir():
        return findings
    for path in sorted(auth_dir.glob("*.json")):
        prefix = path.name.split("-", 1)[0].lower()
        channel = _AUTH_PREFIX.get(prefix)
        if channel:
            st, why, src = _status(channel)
            findings.append(Finding(f"{auth_dir.name}/{path.name}", channel, st, why, src))
    return findings


def render_config(local_llm_url: str = "http://127.0.0.1:8080/v1", local_model: str = "qwen3.5-9b",
                  port: int = 8317, host: str = "") -> str:
    """CLIProxyAPI v8 config with only allowed routes. Secrets come from env vars at write
    time and are never stored in the repo: AISTACK_PROXY_KEY (clients), AISTACK_LLAMA_KEY
    (llama.cpp --api-key), GEMINI_API_KEY (optional)."""
    client_key = os.environ.get("AISTACK_PROXY_KEY", "REPLACE_WITH_A_LONG_RANDOM_KEY")
    llama_key = os.environ.get("AISTACK_LLAMA_KEY", "REPLACE_WITH_LLAMA_SERVER_KEY")
    gemini_key = os.environ.get("GEMINI_API_KEY")
    lines = [
        "# Written by `aistack proxy config`. Only routes the provider terms allow.",
        "# No plan logins (Claude, Gemini CLI, Antigravity) on purpose: see docs/terms.md.",
        "config-version: 8",
        "server:",
        f'  host: "{host}"   # "" = all interfaces; use your Tailscale IP to keep it off other networks',
        f"  port: {port}",
        "management:",
        "  allow-remote: false",
        "access:",
        "  api-keys:",
        f'    - "{client_key}"',
        "routing:",
        '  strategy: "fill-first"',
        "api-keys:",
        "  openai-compatibility:",
        '    - name: "local-llama"',
        f'      base-url: "{local_llm_url}"',
        "      keys:",
        f'        - api-key: "{llama_key}"',
        "      models:",
        f'        - name: "{local_model}"',
        '          alias: "local-qwen"',
    ]
    if gemini_key:
        lines += [
            "  gemini:",
            '    - name: "gemini-api"',
            '      base-url: "https://generativelanguage.googleapis.com"',
            "      keys:",
            f'        - api-key: "{gemini_key}"',
            "      models:",
            '        - name: "gemini-2.5-flash"',
            '          alias: "gemini-flash"',
        ]
    return "\n".join(lines) + "\n"
