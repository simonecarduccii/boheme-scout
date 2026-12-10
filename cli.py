"""Convenience shim: ``python cli.py "goal" --url ...`` (same as ``python -m agent``)."""

from agent.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
