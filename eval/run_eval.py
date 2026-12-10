"""Kept for compatibility: the evaluation now lives in the ``bench`` package.

python eval/run_eval.py [bench options]         # same as: python -m bench --offline-only
python eval/run_eval.py --llm [bench options]   # same as: python -m bench (offline + qwen3:8b)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # allow running as a script

from bench.__main__ import main


def translate(argv: list[str]) -> list[str]:
    """Map the old ``--llm`` switch onto the bench CLI; without it, stay offline."""
    if "--llm" in argv:
        return [arg for arg in argv if arg != "--llm"]
    return ["--offline-only", *argv]


if __name__ == "__main__":
    raise SystemExit(main(translate(sys.argv[1:])))
