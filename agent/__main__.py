"""Allow ``python -m agent "goal" --url ...``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
