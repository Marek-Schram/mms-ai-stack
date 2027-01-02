#!/usr/bin/env python3
"""Talk and draw: keeps one recording in ~/hq/recordings, turns the voice into words here, tells HQ. No AI service.

The page (board/talk.html) sends the video in parts while it records, then one picture and one piece of
voice per drawing. The Handy app on this computer writes the words, so no sound leaves it. HQ gets the
paths of the pictures with the words. Nothing here deletes a recording. HQ_HANDY changes where Handy is.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import board_data
import hq_watch
from board_data import Refused

HANDY = "/Applications/Handy.app/Contents/MacOS/handy"
MIN_FREE = 3_000_000_000  # bytes of disk that a recording must leave
ID = re.compile(r"\d{4}-\d{2}-\d{2}-\d{6}-[0-9a-f]{4}")
FILE = re.compile(r"video\.(webm|mp4)|picture-[1-9]\d{0,2}\.jpg|voice-[1-9]\d{0,2}\.wav")
_listening = threading.Lock()  # one piece of voice at a time, to keep the load low
_sending = threading.Lock()  # a double click sends once


def root() -> Path:
    return hq_watch.hq_dir() / "recordings"


def projects() -> dict:
    """The names for "Send to", and the link to the HQ chat. No notes and no requests."""
    data = hq_watch.load(hq_watch.hq_dir() / "projects.json", {})
    return {"projects": [board_data.text(p.get("name")) for p in board_data.rows(data.get("projects"))], "chat": board_data.chat(data)}


def start() -> str:
    root().mkdir(mode=0o700, parents=True, exist_ok=True)
    name = f"{time.strftime('%Y-%m-%d-%H%M%S')}-{secrets.token_hex(2)}"
    (root() / name).mkdir(mode=0o700)
    return name


def folder(name: str) -> Path:
    path = root() / name
    if not ID.fullmatch(name) or path.is_symlink() or not path.is_dir():
        raise Refused("This recording is not on the Mac mini.")
    return path


def keep(name: str, file: str, at: int, data: bytes) -> None:
    """Write one part at its place. The page sends a part again when it got no answer."""
    path = folder(name) / file
    if not FILE.fullmatch(file):
        raise Refused("Not saved: odd file name.")
    if shutil.disk_usage(path.parent).free - len(data) < MIN_FREE:
        raise Refused("Not saved: the disk of the Mac mini is almost full.")
    with open(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+b") as out:
        if at > out.seek(0, os.SEEK_END):
            raise Refused("Not saved: a part before this one is missing.")
        out.seek(at)
        out.write(data)


def words(name: str, n: int) -> str:
    """What he said in voice-<n>.wav, written by Handy on this computer."""
    path = folder(name) / f"voice-{n}.wav"
    if not path.is_file():
        raise Refused("There is no voice here.")
    handy = os.environ.get("HQ_HANDY") or HANDY
    if not os.access(handy, os.X_OK):
        raise Refused("Your voice is saved, but the Handy app that writes the words is not on the Mac mini.")
    try:
        with _listening:
            r = subprocess.run(["nice", handy, "--transcribe-file", str(path), "--json"], capture_output=True, text=True,
                               timeout=120 + path.stat().st_size / 32_000)  # 32,000 bytes are one second
        line = next(x for x in reversed(r.stdout.splitlines()) if x.startswith("{"))
        return str(json.loads(line)["text"]).strip()
    except (OSError, subprocess.TimeoutExpired, StopIteration, ValueError, KeyError):
        raise Refused("Your voice is saved, but Handy could not write the words.") from None


def clock(seconds) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def send(name: str, project: str, pictures: list[dict], ending: dict) -> Path:
    """Tell HQ: each picture he kept, with what he typed and said around it."""
    here = folder(name)
    project = board_data.text(project)

    def said(n: int, spoken: str) -> str:
        voice = here / f"voice-{int(n)}.wav"
        return f"Said: {spoken.strip()}" if spoken.strip() else f"Said: not written down, listen to {voice}" if voice.exists() else ""

    parts = []
    for i, p in enumerate(pictures, 1):
        path = here / f"picture-{int(p['n'])}.jpg"
        if not path.is_file():
            raise Refused(f"Not sent: picture {i} was not saved.")
        note = p["note"].strip()
        parts.append("\n".join(filter(None, [f"Picture {i} (at {clock(p['at'])}): {path}", note and f"Note: {note}", said(p["n"], p["words"])])))
    last = said(ending["n"], ending["words"])
    if last:
        parts.append(f"After the last picture. {last}" if parts else last)
    if not parts:
        raise Refused("There is nothing to send yet.")
    message = "\n\n".join([
        f"Marek wrote on the HQ board with Talk and draw{f', about {project}' if project else ''}. "
        "He recorded his screen, drew on it and talked. Open every picture: his marks are red. "
        "The words came from speech, so a name can be wrong. The pictures are on the Mac mini: "
        "attach them when you pass this to an agent on another computer.", *parts, f"The whole recording, only if you need more: {here}"])
    with _sending:
        if (here / "sent.md").exists():
            raise Refused("This was already sent.")
        board_data.tell_hq(message)
        with open(os.open(here / "sent.md", os.O_WRONLY | os.O_CREAT, 0o600), "w", encoding="utf-8") as out:
            out.write(message)
    return here
