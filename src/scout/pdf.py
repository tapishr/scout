"""Render an HTML resume to PDF with headless Chrome.

Chrome is the renderer because it is already installed on the operator's
machine and prints HTML/CSS faithfully; adding a PDF library dependency for one
command would not be worth it. The page count is reported so a "1-page" resume
that spilled onto a second page is caught before it is submitted.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from .config import ConfigError

_CANDIDATES = [
    os.environ.get("SCOUT_CHROME", ""),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "google-chrome",
    "chromium",
    "chromium-browser",
]


def find_chrome() -> str:
    for candidate in _CANDIDATES:
        if not candidate:
            continue
        if Path(candidate).is_file() or shutil.which(candidate):
            return candidate
    raise ConfigError("no Chrome/Chromium found — set SCOUT_CHROME to its binary")


def count_pages(pdf: bytes) -> int:
    """Count page objects. Good enough for Chrome's uncompressed page tree."""
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", pdf))


def render_pdf(html: str | Path, output: str | Path | None = None) -> tuple[Path, int]:
    src = Path(html).expanduser().resolve()
    if not src.is_file():
        raise ConfigError(f"no such file: {src}")
    out = Path(output).expanduser().resolve() if output else src.with_suffix(".pdf")
    subprocess.run(
        [
            find_chrome(),
            "--headless",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--print-to-pdf={out}",
            src.as_uri(),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return out, count_pages(out.read_bytes())
