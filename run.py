"""Development entry point.

    python run.py

Reads host/port from the environment via :mod:`app.config` so that the same
command works locally and in a container. Production should run uvicorn (or
gunicorn with uvicorn workers) directly against ``app.main:app``.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make the project importable however this file is invoked — `python run.py`
# from inside the project, or by an absolute path from somewhere else.
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import uvicorn  # noqa: E402

from app.config import get_settings  # noqa: E402


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.environment == "development",
        reload_dirs=[str(PROJECT_ROOT / "app")],
        log_config=None,  # app.logging_setup owns logging
        access_log=False,  # RequestContextMiddleware emits structured access logs
    )


if __name__ == "__main__":
    main()
