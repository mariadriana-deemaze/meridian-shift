"""`python -m shift.ui`, which is the command Compose gives the UI service.

A wrapper and not a second code path: it hands `app.py` to Streamlit's own CLI
and does nothing else, so `streamlit run shift/ui/app.py` and this do the same
thing. Without it the container has no way in, since the process table names
the module rather than the file.
"""

from __future__ import annotations

import sys
from pathlib import Path

APP = Path(__file__).resolve().parent / "app.py"
HOST = "SHIFT_UI_HOST"
PORT = "SHIFT_UI_PORT"


def main(argv: list[str] | None = None) -> int:
    import os

    from streamlit.web.cli import main as streamlit_main

    # Written into the config file Streamlit reads, rather than passed as
    # flags, so that `streamlit run` on the file picks up the same palette.
    _write_config()
    sys.argv = [
        "streamlit",
        "run",
        str(APP),
        "--server.address",
        os.getenv(HOST, "0.0.0.0"),
        "--server.port",
        os.getenv(PORT, "8501"),
        *(argv or []),
    ]
    return int(streamlit_main() or 0)


def _write_config() -> None:
    """`.streamlit/config.toml`, generated from DESIGN.md.

    Streamlit paints its own default palette for the instant before our CSS
    arrives, and on a slow first load that instant is visible. Generated rather
    than committed so there is one source for the tokens.
    """
    from shift.ui.theme import config_toml

    directory = Path.cwd() / ".streamlit"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "config.toml").write_text(config_toml(), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
