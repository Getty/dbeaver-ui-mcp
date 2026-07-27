"""Erlaubt ``python -m dbeaver_ui_mcp``."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
