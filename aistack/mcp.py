"""MCP server over stdio: the same brain, privacy and router tools for every harness.

One server works in Hermes, Claude Code, Codex and Antigravity, so each harness
needs no wrapper skill. Standard library only, newline-delimited JSON-RPC 2.0.

Protocol support:
  2026-07-28  stateless: `server/discover`, version in each request's _meta
  2025-11-25, 2025-06-18  legacy: `initialize` handshake
Requests with an unknown version get UnsupportedProtocolVersion (-32022).
Logs go to stderr only (stdout is the protocol).

Privacy: tools return cloud-safe data by default, because the model that calls
them may run in the cloud. Private note text never leaves through this server.
"""

from __future__ import annotations

import json
import sys
from typing import Callable

from . import __version__, config, notes
from .brain import BrainIndex, build_context
from .privacy import BLOCKED, CLOUD_OK, Rules
from .router import choose
from .usage import Ledger

MODERN = "2026-07-28"
LEGACY = ["2025-11-25", "2025-06-18"]
SUPPORTED = [MODERN] + LEGACY
SERVER_INFO = {"name": "aistack", "version": __version__}
INSTRUCTIONS = (
    "Marek's second brain and AI plan router. Call brain_search before asking Marek a fact. "
    "Call route_job before handing work to another agent. Results never include private note text."
)

ERR_PARSE, ERR_METHOD, ERR_PARAMS, ERR_VERSION = -32700, -32601, -32602, -32022


class ToolError(Exception):
    pass


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


class Server:
    def __init__(self, src: str = "mcp"):
        self.src = src
        self._index: BrainIndex | None = None
        self.legacy_version: str | None = None  # set by initialize
        self.tools: dict[str, tuple[dict, Callable[[dict], dict]]] = {
            "brain_search": (
                {"description": "Search Marek's second-brain notes. Private notes show only their path.",
                 "inputSchema": _schema({"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1,
                                                                                  "maximum": 20}}, ["query"])},
                self.t_search),
            "brain_context": (
                {"description": "Core notes plus the best matches for a task, cut to a size budget. "
                                 "Leaves out private notes.",
                 "inputSchema": _schema({"task": {"type": "string"},
                                         "budget_chars": {"type": "integer", "minimum": 500, "maximum": 40000}},
                                        ["task"])},
                self.t_context),
            "brain_note": (
                {"description": "Save one durable fact about Marek to his brain inbox, tagged with source and date. "
                                "Use stated=true only for his own words. kind=decision puts a decision he made, "
                                "with its reason, on top of decisions/log.md.",
                 "inputSchema": _schema({"text": {"type": "string"}, "stated": {"type": "boolean"},
                                         "kind": {"type": "string", "enum": list(notes.KINDS),
                                                  "description": "default fact"},
                                         "replaces": {"type": "string", "description":
                                                      "decision only: words found in exactly one old decision, "
                                                      "which is then marked replaced and kept"}},
                                        ["text", "stated"])},
                self.t_note),
            "route_job": (
                {"description": "Pick the AI plan lane for a job (claude-code, codex, gemini-agy, local-qwen). "
                                "Does not run anything.",
                 "inputSchema": _schema({"job": {"type": "string"}, "job_type": {"type": "string"},
                                         "sources": {"type": "array", "items": {"type": "string"}}}, ["job"])},
                self.t_route),
            "plan_usage": (
                {"description": "Jobs used per plan lane against its cap, and where each cap comes from.",
                 "inputSchema": _schema({}, [])},
                self.t_usage),
        }

    # ----- tools -----
    @property
    def index(self) -> BrainIndex:
        if self._index is None:
            self._index = BrainIndex()
        self._index.refresh()
        return self._index

    def t_search(self, a: dict) -> dict:
        hits = self.index.search(a["query"], limit=int(a.get("limit", 5)))
        return {"hits": [{"path": h.path, "title": h.title, "privacy": h.privacy,
                          "snippet": h.snippet if h.privacy == CLOUD_OK else None} for h in hits]}

    def t_context(self, a: dict) -> dict:
        pack = build_context(self.index, a["task"], budget_chars=int(a.get("budget_chars", 12000)), cloud_only=True)
        if pack.privacy.level != CLOUD_OK:
            raise ToolError("context holds text that may not leave this machine: " + "; ".join(pack.privacy.reasons))
        return {"files": pack.files, "text": pack.text}

    def t_note(self, a: dict) -> dict:
        ok, why = notes.save(config.brain_path(), str(a["text"]), self.src, bool(a["stated"]),
                             kind=a.get("kind") or "fact", replaces=str(a.get("replaces") or ""))
        if not ok:
            raise ToolError(why)
        return {"saved": True, "where": why}

    def t_route(self, a: dict) -> dict:
        rules = Rules()
        verdict = rules.check(a["job"], [(p, None) for p in a.get("sources", [])])
        d = choose(a["job"], config.load_lanes(), Ledger(), verdict, job_type=a.get("job_type"))
        return {"lane": d.lane, "job_type": d.job_type, "reason": d.reason, "waiting": d.waiting,
                "blocked": verdict.level == BLOCKED}

    def t_usage(self, _a: dict) -> dict:
        led = Ledger()
        out = []
        for name, spec in config.load_lanes()["lanes"].items():
            st = led.status(name, spec)
            out.append({"lane": name, "plan": spec.get("plan"), "used": st.used, "cap": st.cap,
                        "cap_source": st.cap_source, "share": st.share, "enabled": spec.get("enabled", True)})
        return {"lanes": out}

    # ----- protocol -----
    def _version(self, params: dict) -> str | None:
        meta = (params or {}).get("_meta") or {}
        return meta.get("io.modelcontextprotocol/protocolVersion")

    def _result(self, body: dict, modern: bool) -> dict:
        if modern:
            body = {"resultType": "complete", **body,
                    "_meta": {"io.modelcontextprotocol/serverInfo": SERVER_INFO}}
        return body

    def handle(self, msg: dict) -> dict | None:
        """One JSON-RPC message in, one response out (None for notifications)."""
        mid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if mid is None:  # notification, e.g. notifications/initialized
            return None

        def err(code, message, data=None):
            e = {"code": code, "message": message}
            if data is not None:
                e["data"] = data
            return {"jsonrpc": "2.0", "id": mid, "error": e}

        def ok(result):
            return {"jsonrpc": "2.0", "id": mid, "result": result}

        if method == "initialize":
            want = params.get("protocolVersion")
            self.legacy_version = want if want in LEGACY else LEGACY[0]
            return ok({"protocolVersion": self.legacy_version, "capabilities": {"tools": {}},
                       "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS})

        version = self._version(params)
        if version is not None and version not in SUPPORTED:
            return err(ERR_VERSION, "Unsupported protocol version", {"supported": SUPPORTED, "requested": version})
        modern = version == MODERN or (version is None and self.legacy_version is None)

        if method == "server/discover":
            return ok(self._result({"supportedVersions": SUPPORTED, "capabilities": {"tools": {}},
                                    "instructions": INSTRUCTIONS, "ttlMs": 3600000, "cacheScope": "public"},
                                   True))
        if method == "tools/list":
            tools = [{"name": n, **spec} for n, (spec, _) in sorted(self.tools.items())]
            body = {"tools": tools}
            if modern:
                body.update({"ttlMs": 3600000, "cacheScope": "public"})
            return ok(self._result(body, modern))
        if method == "tools/call":
            name = params.get("name")
            if name not in self.tools:
                return err(ERR_PARAMS, f"Unknown tool: {name}")
            args = params.get("arguments") or {}
            schema = self.tools[name][0]["inputSchema"]
            missing = [k for k in schema["required"] if k not in args]
            extra = [k for k in args if k not in schema["properties"]]
            if missing or extra:
                return err(ERR_PARAMS, f"bad arguments: missing {missing}, unknown {extra}")
            try:
                data = self.tools[name][1](args)
                body = {"content": [{"type": "text", "text": json.dumps(data, default=str)}],
                        "structuredContent": data, "isError": False}
            except ToolError as exc:
                body = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
            except FileNotFoundError as exc:
                body = {"content": [{"type": "text", "text": f"not set up on this machine: {exc}"}], "isError": True}
            return ok(self._result(body, modern))
        return err(ERR_METHOD, f"Method not found: {method}")


def serve(stdin=sys.stdin, stdout=sys.stdout, src: str = "mcp") -> None:
    server = Server(src=src)
    for raw in stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": ERR_PARSE, "message": "Parse error"}}
        else:
            resp = server.handle(msg) if isinstance(msg, dict) else {
                "jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()
