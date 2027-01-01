#!/usr/bin/env python3
"""Score brain search on this repo's own public docs and skills. No model, no private note.

  score.py [--held-out]

Each question in tune.json names the file, or files, that answer it. A question scores 1 when such a
file is the first hit, 1/2 when it is second, and so on, and 0 below place 5. The last line is the mean.
--held-out uses other questions. Run it only at the end: it shows if a change only learned tune.json.
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from aistack.brain import BrainIndex  # noqa: E402

PLACES = 5


def notes() -> list[str]:
    found = [*ROOT.glob("*.md"), *(p for d in ("docs", "skills", "proxy") for p in (ROOT / d).rglob("*.md"))]
    return sorted(p.relative_to(ROOT).as_posix() for p in found if p.name != "INDEX.md")


def score(questions: list[dict], search) -> tuple[float, list[str]]:
    """The mean, and a line for each question whose answer was not first. search(text) gives paths, best first."""
    total, lines = 0.0, []
    for q in questions:
        hits = search(q["ask"])[:PLACES]
        place = next((i for i, path in enumerate(hits, 1) if path in q["want"]), None)
        total += 1 / place if place else 0
        if place != 1:
            lines.append(f"{'not found' if place is None else f'place {place}'}: {q['ask']} (first hit: {hits[0] if hits else 'none'})")
    return total / len(questions), lines


def main(argv: list[str]) -> None:
    held_out = argv == ["--held-out"]
    questions = json.loads((HERE / ("held-out.json" if held_out else "tune.json")).read_text())
    with tempfile.TemporaryDirectory(prefix="brain-search-") as tmp:
        brain = Path(tmp, "brain")
        for rel in notes():
            (brain / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, brain / rel)
        index = BrainIndex(brain, Path(tmp, "index.db"))
        try:
            index.refresh()
            mean, lines = score(questions, lambda text: [h.path for h in index.search(text, limit=PLACES)])
        finally:
            index.close()
    if not held_out:
        print("\n".join(lines))
    print(f"{mean:.4f}")


if __name__ == "__main__":
    main(sys.argv[1:])
